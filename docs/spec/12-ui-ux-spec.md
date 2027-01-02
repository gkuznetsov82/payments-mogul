# UI / UX Specification

**Status:** Draft

## Purpose

Information architecture and interaction design for the industrial / command-center experience (no "plastic" UI).

**Cross-references:** player loop, pause, debug mode **`10-player-journey.md`**; simulation pacing **`30-architecture.md`**; control plane **`52-realtime-ui-protocol.md`**.

---

## Simulation controls (required)

- **Pause** — Clearly visible control. The run always completes the **current tick** first, then stops. If pressed while that tick is still in progress (including while intake is open), UI enters **pause pending**; remaining intake continues so commands can still be submitted for the current tick; simulation pauses once current tick processing commits unless the user cancels with **Resume**. If pressed after the current tick has already committed, the run pauses immediately and does not start another tick (**`30-architecture.md`**, **`52-realtime-ui-protocol.md`**).
- **Resume** (or **Play**) — From **paused**, runs simulation **continuously**: each completed tick is followed by configured wall-clock wait, then next tick, until **Pause** (**`30-architecture.md`**). If pressed during **pause pending**, **Resume** cancels the pending pause and continuous play continues. **Speed** (**1×**, **2×**, **3×**) applies only to this **continuous** mode.
- **Next Day** — While **paused**, advances **exactly one tick** (one simulated day), then **returns to paused**. Does **not** start continuous play; **speed** multipliers do **not** apply between **Next Day** presses (**`30-architecture.md`**). Typically **enabled only when paused** (disabled or no-op while continuous play is active—pick one in implementation and document in ADR if needed).
- **Speed** — **1×**, **2×**, **3×** (or equivalent labels) for **continuous** advance after **Resume**; maps to wall-clock pacing **between** ticks; base interval is **configurable** (**`30-architecture.md`**).
- **History window** — The client shows a bounded window of recent events and keeps balances and totals whatever the depth. The depth is set when the client starts; older ticks are read from the server on request. A control to change the depth during a session stays **deferred** (**ADR-0006**, **`60-screen-specs.md`** §TUI history window).
- **Section layout** — World, Books and Accounts split their content into sub-tabs, with a scope selector where a list grows with the world. Obligations, Messages and Logs show the selected row in a detail pane, as Pipeline, Books and Accounts already do (**`60-screen-specs.md`** §Section layout, §Selected-row detail).
- **Reload config + restart world** — Provide explicit control to request server config re-read and world restart; UI should show in-progress restart state and replace displayed world state only after confirmed restart completion event/snapshot.
- **Shutdown server** — Provide explicit control to request graceful server shutdown; UI should show shutdown-pending/offline state after `server_shutdown` event and follow reconnect policy when `will_restart=true`.
- **Reconnect client** — Whenever a client has no live event stream, provide an explicit control to connect again without leaving the client. This covers the halted "server offline" state and the wait between automatic retries. **Reconnect** is a client-session action: it starts no server and sends no control command (**`52-realtime-ui-protocol.md`**, **`60-screen-specs.md`**).
- **Exit client** — Provide an explicit control to leave the client. On the TUI, **Exit** disconnects from the simulation server and restores the terminal. On the web client, **Exit** disconnects this browser session and leaves **Reconnect** available (**ADR-0009**). **Exit** must not request config reload or server shutdown. The simulation process may keep running so a later session can reconnect. **Exit** remains required when the server is already restarting, shut down, or offline. On the TUI, `Ctrl+C` stays reserved for log copy (**`60-screen-specs.md`**) and must not be the only documented way to leave the client. A hidden framework default that is not labeled does not satisfy this requirement.

---

## Control panel (entity decisions)

- While **paused** (or as allowed between ticks), surface a **control panel** for each institution (or asset) the player may steer under the **control graph** (**`31-agents.md`**). Examples of decision families (exact v1 scope is scenario-dependent): **pricing**, **cashback / rewards**, **risk policy**, **marketing campaigns**, **termination or exclusion of user/merchant categories**, **re-routing payment rails**.
- **Feedback:** Show that submitted changes apply **starting the next tick** after the user **resumes** continuous play or presses **Next Day** (whichever advances the clock first) (**`10-player-journey.md`**).

---

## Realtime robustness (required)

- When receiving `server_shutdown` SSE event, show a non-error notice ("Server restarting/shutting down"), then transition to reconnect mode.
- Distinguish expected stream close (preceded by `server_shutdown`) from unexpected transport failure (no shutdown event).
- Reconnect strategy should follow server-provided `reconnect_after_ms` hint when present; otherwise use bounded exponential backoff.

---

## Web client (ADR-0009)

**Binding:** required. Handoff **`93`** is delivered and merged. The browser UI is the primary operator surface. New observability features land there.

- Play URL is `GET /` on the simulation server. The page, `/snapshot`, `/events` and the control endpoints share one origin.
- The always-visible run strip carries Pause, Resume, Next Day, speed, Reload, Shutdown and Exit, plus tick, date, currency, run mode and the single-budget countdown.
- Primary sections match today’s TUI: World, Pipeline, Books, Accounts, Obligations, Messages, Logs. `1`–`7` switch those sections. After handoff `95`, `8` opens Flows.
- Reconnect sits in the lifecycle banner and is shown whenever no stream is live.
- Charts stay out of this slice.
- The web client is on `main` after the merge of handoff `93`. New TUI features are disabled unless they are world-level controls named in **ADR-0009** decision 2.
- Handoff `94` adds web-client filters, in-app links from ledger and account lines to prefiltered movements, World party and product links, and merges World / Controls into World / Agents. The TUI layout does not change. Delivered on `web-client` 2026-12-29. Merged to `main` 2026-12-30.
- While no stream is live, run-strip commands, gate commands, obligation actions and Older are disabled. Exit and Reconnect stay available. The strip does not present a stale `running` mode as live.
- Handoff `95` adds the web section Flows. The operator focuses one party or product and sees the neighborhood around it. The hop count is adjustable while the view is open, from `0` through `8`, default `1`. Key `8` opens the section. The TUI does not gain it. Time-series charts stay deferred. Delivered on `web-client` 2026-12-30. Merged to `main` 2026-12-30.
- Handoff `96` splits web gate actions into every-counterparty and one-counterparty groups, and labels each Balances row as cash in hand, a claim, or cash, with links to the holder and the custodian. The TUI does not change. Delivered on `web-client` 2026-12-30. Merged to `main` 2026-12-30.
- Handoff `103` lets the operator choose any Flows focus from the snapshot, pan, zoom, fit and drag the diagram, set node and layer gaps, read the layers as Transfers and Payments, see a mark move along a committed-tick edge, and open Flows from World, Accounts, Books, Pipeline and detail panes. The TUI does not change. Ready. Not delivered.

## TUI scaling and accessibility (required)

- TUI must target a **baseline viewport** of at least `120x36` (columns x rows) without clipping critical controls.
- For smaller terminals, controls must remain reachable by one of:
  - scrollable control pane, or
  - responsive reflow (for example, two-column controls -> single-column groups), or
  - paged sections with explicit next/prev focusable controls.
- No primary run or session control (**Resume / Pause / Next Day / Reload / Shutdown / Exit**) may render outside visible bounds with no keyboard-accessible path.
- Layout must reserve the largest flexible area for **Recent Events**; this panel should expand with available height and never stay fixed to a tiny static height when vertical space exists.
- When space is constrained, reduce/stack secondary informational blocks before shrinking event log below usable size.

### Keyboard and focus behavior

- Every actionable control must be operable without mouse.
- Visible focus indicator is required for focused button/list/input and for the active scrollable region.
- Scrolling must support keyboard affordances (arrow keys / page keys or documented equivalents).
- Provide a quick-focus shortcut for event log and for control pane.
- Provide a documented **Exit** shortcut that is shown in the TUI shortcut help or footer. The shortcut must leave the client without closing the terminal window.

### Minimum compact-mode requirements

- At or above `100x28`: full controls and event log available with at most one scrollable panel.
- Below `100x28`: switch to compact layout with grouped sections and explicit scrolling/paging hints.
- Below `80x24`: show unsupported-size warning plus fallback navigation that still exposes run controls, server lifecycle controls, and client **Exit**.

### Tick countdown interpretation (required)

- UI countdown logic must follow single-budget timing: `tick_wall_clock_base_ms` is total tick length at 1x, and `intake_window_ms` is the intake slice inside that total.
- During intake-open: show time remaining to intake close.
- After intake-close: show remaining processing time budget for the same tick (or overrun state if exceeded), not a second full-tick countdown.

---

## Contents (to complete)

- Screen map and navigation beyond simulation shell
- Density, hierarchy, expert-tool patterns
- Accessibility and keyboard paths
- Relationship to "Victoria 3 industrial" metaphor (concrete UI motifs)
- Debug **query** / drill-down UX against persisted bucket history (tables, filters)

### Information architecture (pipeline observability)

The web client and, until it is slimmed, the TUI expose the same operator sections:

- Primary operator sections:
  - `Run` (timing controls; always visible strip/section),
  - `World` (comprehensive world view),
  - `Pipeline` (transactions/fees/value transfers),
  - `Books` and `Accounts` (ledger and value-container reconciliation),
  - `Obligations` and `Messages`,
  - `Logs` (command/outcome/event stream).
- World, Books and Accounts use sub-tabs inside the section. Sub-tabs do not add primary sections. On the TUI they do not change `F1`–`F7`. On the web client they do not change `1`–`7` (**`60-screen-specs.md`** §Section layout, §Web client).
- Interaction objective: an operator can trace one transaction path from intent creation through fee accrual to posting/transfer and invoice settlement without leaving the client.
- Expert workflow priority:
  - fast keyboard section switching,
  - consistent identifiers across sections (`tick_id`, `product_id`, `intent_id`, `fee_id`),
  - visible status transitions for deferred settlement (`accrued -> invoiced -> paid`).
