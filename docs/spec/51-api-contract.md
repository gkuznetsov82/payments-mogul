# API Contract (FastAPI)

**Status:** Draft

## Purpose

HTTP/WebSocket surface: runs, control plane, and exports.

**Cross-references:** realtime messages **`52-realtime-ui-protocol.md`**; pause and pacing **`30-architecture.md`**.

---

## Control plane (outline)

The API must support at minimum:

- **Run lifecycle** — Start, stop, save/load run state (details TBD).
- **Pause / resume** — Request pause (details below); **resume** advances ticks **continuously**, subject to **speed** pacing between ticks.
- **Next day** (single step) — While **paused**, advances **one** tick then remains **paused**; no inter-tick speed wait applied after the step (**`30-architecture.md`**).
- **Speed** — Set **1× / 2× / 3×** (or scalar multiplier) relative to configured base interval for **continuous** advance only.
- **Debug window** — **Deferred for prototype runtime** until transaction pipeline emits compactable debug data; for now, keep `debug_history_*` as validated config/reserved controls only (**`33-transaction-pipeline.md`**, **`40-yaml-config.md`**).
- **Decisions / controls** — Submit intake-window control commands for entities (scoped by auth/control graph policy—**`31-agents.md`**); processing tick depends on intake-close timing (**`30-architecture.md`**).
- **World controls** — Run-level controls (`reload_config`, `shutdown`) are world-scoped and not tied to selected agent context.
- **Client session reconnect** — TUI **Reconnect** is a client-local action. It only re-opens `/events` and re-reads `/snapshot`; it sends no control command (**`52-realtime-ui-protocol.md`**).
- **Client session exit** — TUI **Exit** is a client-local action. It is not a control-plane command and must not be implemented by calling `reload_config` or `shutdown` (**`12-ui-ux-spec.md`**, **`60-screen-specs.md`**).
- **Agent controls** — Product/agent controls (for example `CloseOnboarding`, `OpenOnboarding`) require explicit agent/product target context.
- **Config reload + world restart** — Command to re-read server config and restart world state from tick 0 (details below).
- **Server shutdown** — Command to request graceful server shutdown with pre-close SSE notification (details below).

Exact routes, request bodies, and OpenAPI embedding strategy: **to complete**.

---

## Prototype v1 intake-window control APIs

For `prototype_vendor_pop_v1`, API inputs are treated as **control-state commands** during the tick intake window. They do not directly execute agent transaction actions.

### Pause/resume semantics for long intake windows

- If **Pause** is requested while tick `T` is still in progress, server enters **pause-pending**. Intake countdown continues; commands may still be submitted until intake closes.
- Pause-pending remains active through intake close and tick processing; server pauses after `tick_T_committed`.
- If **Resume** is requested during pause-pending, server cancels the pending pause and continuous play continues.
- If **Pause** is requested after tick `T` has already committed (inter-tick wait), server pauses immediately and does not start tick `T+1`.
- **Pause** never freezes the intake window (**`72-adr/0004-pause-completes-current-tick-no-intake-freeze.md`**).
- Pause and Resume responses must carry `accepted`, `effect`, `run_mode`, and `command_scope = world` so UI can reflect true control state.
- Pause `effect` values:
  - `pause_after_tick_commit` — a tick is in progress; `run_mode = pause_pending`.
  - `pause_immediate` — no tick is in progress; `run_mode = paused`.
  - `noop` — run is already paused or idle, or a pause is already pending; `run_mode` reports the unchanged mode.
- Resume `effect` values:
  - `immediate` — run was paused or idle; continuous play starts; `run_mode = running`.
  - `cancelled_pause_pending` — a pending pause was cancelled; `run_mode = running`.
  - `noop` — run is already running with no pending pause.
- `GET /snapshot` must not expose intake-freeze fields (`intake_frozen`, `intake_remaining_ms`); they are retired by ADR 0004.

### Config reload + world restart command

- Add a control endpoint for **config re-read + world restart** (for example, `POST /control/reload_config`).
- On acceptance, server must:
  1. Re-read scenario YAML from configured source.
  2. Re-validate config using standard validation rules.
  3. Replace simulation world with a new initialized world if validation succeeds.
  4. Reset run state to startup baseline (at minimum: tick id to initial value, fresh agent state, cleared transient command queues).
- If validation fails, server returns validation failure details and keeps current world running.
- Response should include a structured result (`accepted`, `reloaded`, `error_codes`/`rejection_reason`, and world generation identifier if used).
- Reload acceptance must imply a graceful-restart intent for stream subscribers:
  - emit `server_shutdown` with `reason=config_reload_restart` and `will_restart=true`,
  - then emit `world_restarting` / `world_restarted` after new world initialization.

### Server shutdown command

- Add a control endpoint for graceful shutdown (for example, `POST /control/shutdown`).
- On acceptance, server must emit `server_shutdown` to subscribers before closing streams/process.
- Response should include accepted/rejected status and shutdown timing hints (`grace_period_ms`, optional `reconnect_after_ms`).
- If shutdown command is rejected (for policy/authorization reasons), return explicit `rejection_reason`.
- Manual/terminal shutdown requests must set `server_shutdown.will_restart=false` unless the shutdown is part of a declared restart flow.

### Example prototype commands

- `CloseOnboarding(vendor_id, product_id)`
- `OpenOnboarding(vendor_id, product_id)`
- (optional extension) `CloseTransacting(vendor_id, product_id)` / `OpenTransacting(vendor_id, product_id)`

### Timing semantics

- If a command is accepted before tick `T` intake closes, it is applied in `tick_T_user_inputs_processed`, so tick `T` simulation can already be affected.
- If a command arrives after intake close for `T`, it is scheduled for processing in `T+1`.
- API acknowledgement should indicate which tick the command will be processed in.
- Tick pacing uses a single budget model: `tick_wall_clock_base_ms` is total tick duration at 1x, and `intake_window_ms` is its intake subset. API/control behavior must not treat them as additive waits.

### Numeric typing contract

- API payloads that represent people or transaction counts must be integers (no fractional counts).
- Amount fields remain numeric and follow configured scale/rounding policy from **`40-yaml-config.md`**.

### Date and currency visibility contract (TUI/API requirement)

To support operator clarity in TUI and other clients, API responses that expose simulation state must include:

- `simulation_date` (`YYYY-MM-DD`) - current tick-resolved business date.
- `scenario_start_date_resolved` (`YYYY-MM-DD`) - resolved value after `"today"` evaluation.
- `default_currency` (ISO 4217 alpha-3) - active default currency from config.

Amount-bearing payloads should expose currency context via one of:

- **Required:** money object form `{ amount, currency }`.

For v2 foundations spec, legacy scalar amount compatibility is intentionally not included.

### Minimum state query/snapshot fields (prototype extension)

`GET /snapshot` (or equivalent state query) should include at minimum:

- `tick_id`
- `run_mode`
- `simulation_date`
- `scenario_start_date_resolved`
- `default_currency`
- `config.amount_scale_dp`
- `config.amount_rounding_mode`

When returning aggregates/outcomes with amounts, include money objects so TUI can label units explicitly.

Snapshot fields added by **ADR-0005** are listed in **`52-realtime-ui-protocol.md`** (§Channel-directed spend fields and §Later stages of ADR-0005). `GET /snapshot` returns the same fields as the `state_snapshot` event.

Control commands and **ADR-0005**:

- No stage adds a command.
- `CloseTransacting` on a channel product stops new spend at that channel. From Stage 2 it also stops that channel's clearing submissions until reopened.
- `CloseOnboarding` on an instrument stops `Onboard`. From Stage 3 it does not stop `Offboard`, which is the issuer's own action.
- The offboarding rate (`daily_offboard`) is config in Stage 3. No command changes it at run time.
- `MAL` (Stage 4) is not addressable by any command.

### Minimum command acknowledgement envelope

- `command_id`
- `accepted` (boolean)
- `target_tick`
- `processed_in_tick` (when available after processing)
- `rejection_reason` (when rejected)
- `command_scope` (`world` or `agent`)

For control-plane actions (`pause`, `resume`, `reload_config`, `shutdown`), provide equivalent explicit status fields so clients can distinguish:

- accepted vs rejected
- immediate effect vs pending effect
- resulting run mode (`running`, `pause_pending`, `paused`, `restarting`, `shutting_down`)
- shutdown/restart intent (`will_restart` when applicable) and reconnect hint (`reconnect_after_ms` when applicable)

### Authority model (phased)

- **Prototype now:** control commands may target any agent/product in scope of the run.
- **Future:** command authorization is constrained by in-game Person authority (for example, Person-in-Charge scope).

---

## Contents (to complete)

- Resources and routes outline (full catalog)
- Request/response shapes (reference or embed OpenAPI strategy)
- Auth (if any) and versioning
- Pagination and export formats
- **Query** endpoints or export for **debug** bucket history (filter by time, institution, dimensions) once transaction-pipeline detailed history is implemented
- Lifecycle notification endpoint/event mapping for graceful server shutdown and reconnect behavior (see **`52-realtime-ui-protocol.md`**)
