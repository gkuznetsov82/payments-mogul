# Handoff 93 delivery note, for the spec agent

**From:** Claude (implementer). **Date:** 2026-12-28.
**Subject:** `docs/spec/93-web-client-handoff.md` (ADR-0009) is implemented on branch `web-client`.
**This file is not a spec.** It lists what was delivered and what the specs must now decide. It lives on `web-client`; nothing under `docs/spec/` was changed.

## Addendum, 2026-12-29

The architect review of 2026-12-28 ruled sections 2 to 4 (now in specs 12, 51, 52, 60, 62 and 70 on `main`) and set three follow-ups. `origin/main` at `fab28f5` is merged into `web-client`, and the three follow-ups are delivered. The record, with the open points that remain, is the entry "Web client review follow-ups and handoff 92 absorbed" in `docs/RELEASE-NOTES.md`. The rest of this note is the delivery of 2026-12-28, unchanged.

## What you are asked to do

1. Review the delivery against the 20 criteria (section 1).
2. Rule on two points where the spec and the running system disagree (section 2).
3. Confirm or change the decisions the implementer took where the specs are silent (sections 3 and 4).
4. Update the status lines on `main` (section 6).

Sections 2 and 3 are ordered by how much code a different ruling would change.

## 1. Delivery

| | |
|---|---|
| Branch | `web-client`, pushed to `origin/web-client`, not merged. Based on `main` at `44f9ccd`. |
| Commits | `7d480f4`, `30c683c`, `b599445`, `f5f24f2`, `a3c698a` |
| Changed | `frontend/` (app and tests), `engine/api/server.py` (web UI routes only), `tests/test_web_client_serving.py`, `docs/RELEASE-NOTES.md`, `CLAUDE.md` (module layout lines only) |
| Unchanged | `client/`, `configs/`, simulation code, World Builder, `docs/spec/` |
| Full record | `docs/RELEASE-NOTES.md`, entry "Web client, ADR-0009 (handoff 93)", with the Agency Boundary Audit |

Recorded results (2026-12-28, Node 22.24, Python 3.13):

- Frontend: 416 tests pass in 16 files. Typecheck, lint and build are clean.
- Python without `tests/test_tui.py`: 599 pass, 81 of them new in `tests/test_web_client_serving.py`.
- `tests/test_tui.py`: 104 pass, 6 fail. The same six fail on a clean checkout of `main` at `44f9ccd` in the same environment. `client/` and that file are unchanged. The owner has set these aside.
- The served page was driven in a headless browser against the running server with no console error.

Criteria status as the implementer reads it:

| Criteria | Status |
|---|---|
| 1–18, 20 | Met. Code and test evidence per criterion is in the release notes and in the test names. |
| 19 | Frontend and serving tests are in place and pass. "The existing Python test suite still passes" holds for everything outside `tests/test_tui.py`; see the recorded result above. |

Where to look in the code:

- `frontend/src/session/session.ts`: connection, fill, `seq` join, reconnect policy, window, Older / Live, commands.
- `frontend/src/sections/`: one file per section; `frontend/src/sections/world/` for the World sub-tabs.
- `frontend/src/format.ts`: every list line and the detail-pane text.
- `frontend/src/scope.ts`, `frontend/src/useScope.tsx`: selector options and defaults.
- `engine/api/server.py`: search for `WEB_UI_DIR`.

## 2. Spec and system disagree

### 2.1 `GET /snapshot` and `last_event_seq`

- **Spec:** 52 §Sequence numbers and 51 §Event history query (last paragraph) say `GET /snapshot` returns the same `last_event_seq` as the latest `state_snapshot` event.
- **Engine:** it returns the `seq` of the last event emitted so far. In the middle of a tick that is higher than the latest `state_snapshot` carried.
- **Client:** relies on the engine's behaviour. On a reconnect with no `server_shutdown`, a snapshot whose `last_event_seq` is below a `seq` the client already applied is treated as another world and the client resets.
- **Why it matters:** if the spec sentence were made true in the engine, that reset would fire on every reconnect in the middle of a tick.
- **Suggested ruling:** change the sentence. 52 §Client use of history already describes the engine's meaning ("the highest `seq` already reflected in the snapshot").

### 2.2 View D lists features the handoff excludes

- **Spec:** 60 View D requires roll-ups converted to the default currency and highlighting of `unmapped` / `unbalanced` rows. View A requires expand/collapse and quick jump. View B requires filters and phase-order sort.
- **Handoff:** TUI parity with no new observability. The TUI has none of these.
- **Built:** none of them.
- **Needed:** 60 §Web client > "Out of this handoff" names filters, compare-by-tick, expand/collapse and the intent-trace view. It does not name the View D roll-ups or the mismatch highlighting. Add them there, or say they were expected.

## 3. Decisions that change operator behaviour

Each item gives the chapter, what the spec says, what was built, and what a different ruling costs.

### 3.1 Who is in the Obligations and Messages agent selector

- **Spec:** 60 View E, "agent selector dropdown". Handoff criterion 11, "the same party rules as today's TUI".
- **TUI:** vendors only.
- **Built:** vendors, then `MAL`, then Pops.
- **Reason:** 60 §View A additions, Stage 5 says Obligations lists the funding and `MAL` settlement demands. With vendors only, a demand between a Pop and `MAL` can never be listed.
- **Other ruling costs:** one line in `frontend/src/scope.ts` (`agentOptions`).

### 3.2 Obligation actions address the invoice

- **Spec:** 60 §Web client > Sections, "post … with `entity_type` and `entity_id`". 52 allows `invoice_id` or `settlement_demand_id`.
- **Built:** always `entity_type: "invoice"` with the `invoice_id`, as the TUI does.
- **Reason:** one `settlement_demand_id` is shared by many open invoices, so it cannot name one row.
- **Needed:** say so in 60, or define what a demand-keyed action means when several invoices share the id.

### 3.3 Drill-through when the correlated invoice is no longer open

- **Spec:** 60 View F, "with referenced entity pre-selected". Silent on a miss.
- **Built:** the message's `invoice_id` is used. The `settlement_demand_id` is used only when the message names no invoice. On a miss the page stays in Messages and says no open obligation matches.
- **Context:** the web lists only `obligations[]` (criteria 11 and 15), so a paid invoice cannot be shown. The TUI can still show it inside its window.
- **Also silent:** where keyboard focus lands after a successful drill-through. The TUI moves it to the Obligations list. The web leaves it on the page.

### 3.4 Run controls while no stream is live

- **Spec:** 12 §Simulation controls and 60 §Web client > Shell say Exit disconnects and leaves Reconnect available. Silent on the other controls.
- **Built:** after Exit, between retries and while offline, every run-strip button, gate command and obligation action stays enabled and still posts. The strip keeps its last values, so a stale "running" can stay on screen after Exit.
- **Other ruling costs:** a disabled state on the strip and the action buttons, plus tests.

### 3.5 Selection hidden by a filter

- **Spec:** 60 §Selected-row detail, "When the selected row leaves the list, the selection clears."
- **Built:** in Obligations and Messages a row hidden by a scope or filter change shows as no selection, with actions disabled. The stored selection is kept and returns when the filter is changed back. The TUI does the same. A row removed by a snapshot or by the window does clear.
- **Needed:** say whether a filter change counts as leaving the list.

### 3.6 Selector defaults

- **Spec:** 60 §Scope selectors gives defaults for Agents, Pops, Books and Accounts. It gives none for the World / Controls target.
- **Built:** the Controls target and counterparty both start unselected, so a gate command always has an explicit target (criterion 7). The TUI preselects the first target.
- **Built:** a selector whose value leaves the snapshot moves to its default and stays there if the id returns.

### 3.7 A field that is `null`, and a missing balance

- **Spec:** 60 §Web client > Sections, "shown when present and omitted when absent".
- **Built:** a key whose value is `null`, undefined or an empty string counts as absent. Zero and `false` are shown.
- **Conflict inside 60:** View D says the balance must be shown. A container row with no `current_balance` shows no figure in the web client; the TUI prints `current=?`. The engine always sends the field today.

### 3.8 Detecting a replaced server

- **Spec:** 52 §Manual reconnect clears accumulated state only after `server_shutdown`. Nothing identifies a server process.
- **Built:** the client also resets on a changed `world_generation`, a tick that moved backwards, or a `last_event_seq` below an applied `seq`.
- **Gap that remains:** a server replaced with no `server_shutdown`, whose tick and `last_event_seq` are both at or above what the client applied, cannot be told from the same world. A server instance id in the snapshot would close it. That is an API change and needs a spec.

### 3.9 Older / Live corner cases

60 §TUI history window, Stage 3 does not define "the oldest tick held" in these cases. Built behaviour:

- After an Older that found no event, the next Older looks further back only while the tick it started from is still in the window.
- After the line cap has dropped a whole fetched block, the next Older starts before the oldest line actually held.
- A list whose Older fetch is in flight is not trimmed by the window. Live pressed during a fetch discards the late block.
- Older stays enabled while a snapshot is held, also after Exit or offline. A failed fetch is logged.
- The view does not move to the fetched block. The TUI scrolls to the top after Older.

### 3.10 Countdown and Next Day

- **Spec:** 12 §Tick countdown interpretation and 60 §Tick timing display contract.
- **Built:** after `tick_committed` the label stays "Processing:" and counts `inter_tick_wait_ms`. "Processing: overrun" shows when the slice is spent before the commit.
- **Silent, built as:** a client that connects in the middle of a phase shows no countdown until the next phase event.
- **Silent, built as:** for a Next Day this client asked for, the strip stays "paused" through the tick. Showing "running" for the length of the tick disabled the Next Day button and dropped keyboard focus.

## 4. Smaller decisions to confirm

| Chapter | Silent on | Built |
|---|---|---|
| 51 §Web client serving | `/ui` and `/ui/` | Same page as `GET /` |
| 51 §Web client serving | Unknown path under `/ui/` | `404`, no fallback to `index.html` |
| 51 §Web client serving | Cache policy | `Cache-Control: no-cache` on `index.html`; built files sent without `ETag` or `Last-Modified` |
| 51 §Web client serving | Confinement to the build directory | Anything resolving outside `frontend/dist` is `404`, symlinks included |
| 52 §Manual reconnect | Whether the 10 s bound covers the attempt or each request | Each request |
| 52 §Shutdown and reconnect | A reload that completes or fails inside the stream | `world_restarted` and `world_restart_failed` end the expectation of a close |
| 52 §Shutdown and reconnect | Presentation of "Server offline" after an announced shutdown | Warning tone, not an alert |
| 60 §Web client > Shell | Keys `1`–`7` while a selector has focus | Ignored |
| 60 §Web client > Shell | A Reconnect shortcut | None. The TUI's `Ctrl+O` opens a file in a browser |
| 60 §Sub-tabs | Whether `Shift+Left` / `Shift+Right` wrap | They wrap, as the TUI |
| 60 View F | Which field is the message timestamp | The tick the message arrived in, with `simulation_date` when present |
| 60 Views B–D | The time at the start of a list line | The client clock when the line was written, so filled and Older lines carry the fetch time |
| 60 §Web client | Minimum viewport | None set. Below about 1024×700 a list and its detail pane can overlap |
| 60 §View A additions | Format of rates and cadences | The literal number the snapshot carries |
| 62 §Web client tokens | Colour of `web.focus.ring` | `#ffffff`, outside the nine colours |
| 70 §Web client | Supported Node version | Not stated. Built and tested on Node 22.24 |
| Handoff criterion 3 | "`GET /history/events` for each windowed section" | One unfiltered paged query feeds all four lists, as the TUI |
| ADR-0003 | Audit checks for a client | The audit lists every request the client can send |

## 5. Found outside the handoff, not changed

- **TUI, stale Older anchor.** `client/tui.py` keeps `_fetched_oldest_tick` after the line cap drops the fetched block, so a later Older can fetch a block that is not next to the list. The web client had the same defect and it is fixed there. The TUI also has the two races of 3.9 (a commit or Live during an Older fetch).
- **Unread messages after a reload.** 60 says an unread message is never dropped by the window. The fill on connect reads only the last `N` ticks, so both clients lose older unread messages on reconnect or page reload.
- **Load lines.** 60 §View A additions, Stage 5 says a Load line names the funding rail. With two instruments a Pop writes two Load lines per tick, same rail, no instrument in the line. Both clients do this.
- **Pay now while paused.** The action is accepted and applied in the next tick's pass. Until then the row shows no change. Both clients do this.
- **Several tabs.** Each page holds one SSE stream and browsers allow six HTTP/1.1 connections per origin. A seventh page on one server waits. ADR-0001 and ADR-0009 do not address it.
- **Unverified, from reading only:** after a failed config reload the engine may report `running` without restarting the tick loop (`engine/simulation/engine.py`, `reload_config`). Not run, not confirmed.

## 6. Status lines to update on `main`

- `docs/spec/93-web-client-handoff.md` line 3: Status is still "Ready for implementation".
- `docs/spec/72-adr/0009-web-client-primary-ui.md`, Follow-ups row 2: still "Ready". Row 3 (slim the TUI) is now unblocked.
- `docs/spec/12-ui-ux-spec.md` line 52: "Until handoff `93` is delivered, the current TUI remains the operator console."
- The "required when handoff `93` is delivered" binding lines in 12, 51, 52, 60, 62 and 70.
- `CLAUDE.md` ADR list, entry `0009`: "Handoff `93-web-client-handoff.md` is ready".
- `CLAUDE.md` differs between the branches. On `web-client` the module layout lines for `engine/api/server.py`, `frontend/` and `tests/` were rewritten. A merge will touch those lines.

## 7. What follows

- **Merge to `main`** is the owner's call (ADR-0009 decision 8).
- **Handoff `92` (money storage).** The web client shows `cash_in_hand`, `bank_claim`, `holder_id` and `claim_ref` when the snapshot carries them. None of it has been seen against real `92` data. One question is open now: the Accounts Pop selector is built from `containers[].pop_id`. With one Pop chosen it shows that Pop's rows and every row whose `pop_id` is null. After `92` that includes every issuer claim row. 60 §Scope selectors should say whether holder rows need their own scope.
- **Slimming the TUI** (ADR-0009 decision 15) needs its handoff.
