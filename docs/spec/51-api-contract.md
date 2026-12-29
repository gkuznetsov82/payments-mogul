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
- **Debug window** — No control endpoint. The server retains `debug_history_max_ticks` ticks of events and serves them through the event history query below (**ADR-0006**, **`40-yaml-config.md`**).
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
- `DisableTx(vendor_id, product_id, counterparty_id)` / `EnableTx(vendor_id, product_id, counterparty_id)` — ADR-0007. `counterparty_id` is a vendor id or a Pop id. A command that names `mal_id` is rejected like a command for an unknown party.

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
- `CloseOnboarding` on an instrument stops `Onboard`, as before.
- `MAL` (Stage 4) is not addressable by any command.
- ADR-0007 adds `DisableTx` and `EnableTx`. They name the creditor product and one counterparty. They do not flip `accepting_transact`.

### Event history query (ADR-0006)

**Binding:** required. Handoff **`83`** (Stage 2 of **ADR-0006**) is delivered. What is recorded, and for how long: **`52-realtime-ui-protocol.md`** §Event history.

`GET /history/events` returns recorded stream events of the current world generation.

Query parameters, all optional:

- `from_tick` (`integer`, `>= 0`) — first tick to return. Default: the oldest retained tick.
- `to_tick` (`integer`, `>= from_tick`) — last tick to return. Default: no upper bound.
- `event` (`string`, repeatable) — return only these event names. A name that matches nothing returns nothing.
- `product_id` (`string`) — return only events whose payload `product_id` equals it.
- `after_seq` (`integer`, `>= 0`) — return only records with a higher `seq`. Used for paging.
- `limit` (`integer`, `1..5000`, default `500`) — most records in one response.

Response:

- `world_generation`
- `retained_from_tick`, `retained_to_tick` — the lowest and highest tick that have a record. Both null when the store is empty.
- `events` (`array`), ordered by `seq` ascending. Each entry carries `seq`, `tick_id`, `event` and `data`. `data` is the payload as it was sent on the stream.
- `next_after_seq` — the `seq` to pass as `after_seq` for the next page, or null when no record is left for this query.

Rules:

- A tick range outside retention is not an error. The response holds what is retained, and the `retained_*` fields tell the client what exists.
- An invalid parameter returns HTTP `400` with a `rejection_reason`:
  - `invalid_tick_range` — a negative tick, or `to_tick < from_tick`,
  - `invalid_limit` — `limit` outside `1..5000`,
  - `invalid_cursor` — a negative `after_seq`.
- The query is read-only. It is not a control command and is never queued for a tick.
- One tick is one simulated day, so a client converts a date period to ticks with `scenario_start_date_resolved`. The query takes no date parameters.

`GET /snapshot` returns the snapshot additions of **`52`** §Event history. Its `last_event_seq` is the `seq` of the last event emitted so far in the current world generation, as **`52`** §Sequence numbers states.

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

## Web client serving (ADR-0009)

**Binding:** required. Handoff **`93`** is delivered on `web-client`.

- Vite builds `frontend/` to a production bundle. The simulation server serves that bundle. Play does not require a separate UI server.
- `GET /` returns the built `index.html` when the build is present. When it is absent, `GET /` returns a short page that names the build command (`npm run build` in `frontend/`).
- `GET /ui` and `GET /ui/` return the same page as `GET /`.
- Built assets are served under `/ui/`. An unknown path under `/ui/` returns `404` and does not fall back to `index.html`. A path that resolves outside the build directory, including through a symlink, returns `404`.
- `index.html` is sent with `Cache-Control: no-cache`. Built files may be sent without `ETag` or `Last-Modified`.
- Existing API routes keep their paths and responses.
- The server adds no CORS middleware for this slice. The browser loads the UI and calls the API on the same origin.
- Serving the UI does not change simulation outcomes, snapshot shape, or history retention.

## Contents (to complete)

- Resources and routes outline (full catalog)
- Request/response shapes (reference or embed OpenAPI strategy)
- Auth (if any) and versioning
- Pagination and export formats
- Further **query** filters and export for event history (by date, institution, dimensions; download formats), beyond §Event history query
- Lifecycle notification endpoint/event mapping for graceful server shutdown and reconnect behavior (see **`52-realtime-ui-protocol.md`**)
