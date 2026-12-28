# Web Client Ideation 2026-12-27

**Status:** Ideation only. This note is not a numbered spec, not an ADR, and not a handoff. Numbered chapters and ADRs remain authoritative. Nothing here is ready for implementation.

**Owner rulings 2026-12-27:** decisions 1, 2, 3, 4, 6 and 7 below are accepted, with the TUI wording in decision 2. Decision 5 (how the browser loads the UI) is still open. Web-client work proceeds on a separate branch with a separate Claude agent, in parallel with the main pipeline.

The TUI is a working operator console for the current prototype. It is already the wrong primary client for the scale Payments Mogul is aiming at. The mandatory stack already names React, Tailwind and Recharts as the UI. `frontend/` is still the Vite starter. World Builder is the only real web surface, and it inspects YAML, not a running world.

This note answers two questions: what a proper web UI would take, and whether the TUI should be retired or kept slim.

---

## Why the TUI is already at its limit

The default world is still small: seven vendors, one Pop, two prepaid instruments, one card channel, `MAL`. Even at that size the TUI needed bounded history (ADR-0006), section sub-tabs and scope selectors (handoff `90`), and a line cap.

Measured on the default config before the history work: about 272 stream events per tick at tick 455; first opening of Pipeline took seconds because the client rendered every retained line. After ADR-0006 the cost of a tick no longer grows with run length. The cost of a **world** still does. Lists, trees, filters, compare-by-tick, and drill-down from a ledger total to the postings that made it are all specified in `60-screen-specs.md` and still out of scope for the TUI (`90` left filters, compare modes, and expand/collapse unimplemented).

The vision in `00` and `01` is a Dwarf Fortress of payments: accounting snapshots every tick, reports, charts, what-if analysis. Session notes put a later world at about 1k–100k Pop slices and 50–100 institutions. A 120×36 character grid cannot carry that. Charts are deferred in the prototype (`71`) and specified as Recharts (`61`), which the TUI cannot host.

The TUI also concentrates client logic in one Textual app (`client/tui.py`, about 4,000 lines, with about 4,900 lines of TUI tests). Every new snapshot field, gate, or obligation action has been added there. That path does not scale as the player surface.

---

## What already exists

A web client does not need a new simulation protocol. The control plane and the stream are already client-agnostic:

- REST: `/health`, `/snapshot`, `/history/events`, pause / resume / next day / speed, `/command`, pay / hold / release, reload, shutdown.
- SSE `/events` with `seq` on every envelope (ADR-0001, ADR-0006).
- Snapshot carries current state, open obligations, ledger totals, container balances and movement totals, history settings, `last_event_seq`.
- History is paged by `seq`, filterable by tick range, event name, and `product_id`.
- Intake-window command timing, pause-pending, reconnect, and world restart are specified in `51` and `52`.

World Builder already proved the delivery shape: a React app, built and served as static files by a FastAPI process (`engine/world_builder/service.py` mounts `/ui`). The simulation server does not yet serve a UI, and it has no CORS middleware. A browser client on another origin would need one of those two.

`frontend/` has React 18, Tailwind 4, and Recharts 3 installed, and still renders the Vite counter demo. Design tokens (`62`), chart inventory (`61`), KPI definitions (`23`), and content style (`13`) are drafts. Screen specs (`60`) and UX (`12`) are written for the TUI.

ADR-0008 money storage (handoff `92`) is ready and not delivered. It changes Pop funds, containers, and Load naming. A web client started before `92` lands would be rewritten against the new snapshot.

---

## What a proper web UI would take

The work is mostly client and spec. The engine already emits the facts. The missing pieces are presentation, query, and a few API conveniences.

### 1. Owner decisions, then specs

Before a handoff, the numbered UI chapters have to stop being TUI-only.

- `12-ui-ux-spec.md`: information architecture for a browser shell; which controls stay always visible; keyboard paths that still work; relationship to the industrial / command-center look.
- `60-screen-specs.md`: per-screen contracts for the web client. The current Views A–F remain the operator jobs. The web client is where the still-unmet interactions belong: filters, hierarchical books and accounts, compare-by-tick and compare-by-date, drill from a total to contributing rows, jump from a message to the obligation.
- `61-charts-and-metrics.md` and `23-metrics-kpis.md`: which series exist, at what grain, from which snapshot or history fields. Charts without KPI definitions become decoration.
- `62-design-tokens.md`: palette, type, density, focus. World Builder currently uses its own CSS, not these tokens.
- `13-content-style.md`: labels, money formatting, error tone.
- `51` / `52`: serving the built UI from the simulation server (or CORS), and any history filters a browser will actually use (agent, date-as-tick, download). ADR-0006 open questions 1–5 stay relevant here.
- `70-test-strategy.md`: frontend test scope. World Builder already uses Vitest and Testing Library; the simulation UI should follow that, plus a thin contract test that the client can join `/snapshot` and `/events` by `seq`.

A costly-to-reverse choice belongs in an ADR: primary client, TUI role after the web client exists, and whether the simulation server serves the built assets. SSE versus WebSocket does not need reopening for this; ADR-0001 still fits a one-way event stream plus HTTP commands.

### 2. Serving and session

- Build the React app and serve it from the simulation process, the same way World Builder serves `/ui`. Same origin avoids CORS and keeps one URL for local play.
- Keep World Builder a separate app. It authors and inspects YAML. The simulation UI observes and steers a running world. Merging them would mix two products.
- Reuse the TUI session rules: one stream, fill history on connect, join by `seq` and `last_event_seq`, discard a history page from another `world_generation`, treat `server_shutdown` as a lifecycle event, reconnect without sending a control command.
- Bound what the browser holds, as ADR-0006 already requires of every client. Current state comes from the snapshot. Windowed logs come from history plus the live stream. Do not accumulate balances from events.

### 3. First useful shell (operator parity)

A first web client is done when an operator can do, in the browser, what the TUI can do today:

- Run strip: tick, date, currency, run mode, intake countdown, Pause / Resume / Next Day / speed, Reload, Shutdown, Reconnect.
- World: summary, one vendor or `MAL`, one Pop, gates including `DisableTx` / `EnableTx`.
- Pipeline, Books, Accounts, Obligations, Messages, Logs, with selected-row detail.
- Obligation actions: pay now, hold, release hold.
- History window, Older / Live, fill on connect.

This stage is a port of the current operator console onto a surface that can later grow. It should read ids from the snapshot. No vendor, product, or Pop id belongs in the client.

### 4. Scale features the TUI cannot carry

These are the reason to build the web UI:

- Filter Pipeline, Books movements, and Accounts movements by product, counterparty, fee or demand id, and tick or date range. The history endpoint already accepts tick range, event name, and `product_id`. Agent and date filters are ADR-0006 open question 2.
- Hierarchical Books and Accounts, with expand and collapse, and a jump from a total to the postings or transfers that produced it.
- Compare two ticks or two dates on books and containers.
- Trace one `root_intent_id` from the Pop root through hops, fees, postings, transfers, invoice, and settlement, without leaving the path.
- Tables that stay usable when the world has tens of vendors and hundreds of products: virtualized rows, sticky headers, column choice, copy of the visible slice.
- Messages as an attention queue that opens the correlated obligation.

### 5. Charts and reports

Phase 2 of the roadmap already names charts. A web client is the first place they can exist.

- Time series of stocks the snapshot already has: wallet funds, instrument balances, cash stocks, `MAL` absorption, authorized versus cleared volume, open obligations.
- P&L and KPI lines once `23` defines them. Until then, chart only fields the snapshot and `tick_committed` already emit.
- Keep chart updates on the post-commit snapshot, not on every intra-tick event, so display work stays bounded.

Normal-play retention (`30`) still says long-run statistics are end-of-day aggregates. The current server keeps only `debug_history_max_ticks` of detailed events (30 on the default world) and loses them when the process exits. Charts over a long run need either a longer aggregate series on the server or a file-backed store (ADR-0006 open question 1). That is an engine/API decision, not a chart-library decision.

### 6. Later player surfaces

`10-player-journey.md` still describes a person, a control panel, reports, save/load, and eventually diplomacy. Those are game systems. The first web UI should be the operator / debug console the TUI already is, with room for a player chrome later. Building character creation before books and pipeline drill-down would invert the product.

World Builder stays the authoring tool. A later link from the simulation UI to “open this world’s YAML in World Builder” is enough coupling.

---

## Suggested delivery order

The owner ruled on 2026-12-27 that web-client work starts in parallel with handoff `92`, on a separate branch. The first web client therefore reads the snapshot the server currently emits, and absorbs ADR-0008 fields when `92` lands on `main`.

1. Owner decisions on TUI role, serving, and whether the first web client is operator-parity or operator-parity plus filters. Decisions 1–4, 6 and 7 are ruled; decision 5 is open.
2. Spec pass: `12`, `60`, `62`, serving notes in `51`/`52`, test scope in `70`. Charts wait until `23`/`61` name the series.
3. ADR for primary client and TUI role.
4. Handoff: serve the built app; session shell; run controls; snapshot views.
5. Handoff: remaining operator views and obligation actions (parity with the TUI).
6. Handoff: filters, trees, drill-down, intent trace.
7. Handoff: charts, after KPI and retention decisions.

Each handoff stays client-plus-serving unless a named API gap blocks it. The simulation rules do not change because the client is a browser.

---

## TUI: retire, or keep slim

**Owner ruling 2026-12-27:** keep a slim TUI as basic server control. New TUI features are disabled unless they relate to world-level controls.

### Why not retire it now

- It is the only running client. Engine handoffs still prove operator-visible fields in the TUI (`60` View A additions, `92` snapshot and TUI).
- It is useful on a machine with a terminal and no browser, and for a quick look at a local `dev.py` server.
- Retiring it before the web client can pause, inspect, pay, and reconnect would leave the project with no operator surface.
- The TUI tests are a large part of how client protocol bugs were caught. Those tests stay valuable until a web client has equivalent coverage.

### Why not keep growing it

- Every new observability feature specified in `60` (filters, trees, compare, drill-down) fights the character grid.
- Dual full clients double every snapshot-field change. ADR-0008 already requires TUI updates. A second full client without a freeze would triple that work.
- The TUI’s remaining job is local operation and protocol smoke, not the Dwarf Fortress play surface.

### Slim TUI, after web parity

Keep:

- Connect, reconnect, exit.
- Run controls: Pause, Resume, Next Day, speed, Reload, Shutdown.
- Status: tick, date, run mode, intake phase, lifecycle banner.
- A short live log of lifecycle, command acks, and operator messages.
- Enough world summary to see that the server is alive: tick totals, `MAL` absorbed, maybe one Pop’s own funds.

Drop from the TUI, once the web client has them:

- Pipeline, Books, Accounts, Obligations, and Messages as full working views.
- History Older / Live browsing.
- Counterparty-gate workflows and obligation pay / hold, if the web client is the place those actions live.
- Sub-tabs and scope selectors whose only purpose was to make a growing world fit in 120 columns.

Until web parity, the current TUI remains the operator console so books, pipeline and obligations stay reachable. New TUI features stay disabled unless they are world-level controls: Pause, Resume, Next Day, speed, Reload, Shutdown, Reconnect, Exit. An engine handoff such as `92` may still show new snapshot fields in views the TUI already has. It does not add TUI sections, filters, or workflows. New operator features go to the web client.

### What “slim” is not

A slim TUI is still a real client of `51`/`52`. It still fills nothing it cannot show, still treats shutdown and restart as lifecycle, and still never writes simulation state except through control commands. It is a console, not a second game UI.

---

## Decisions for the owner

1. **Primary client.** Accepted 2026-12-27. The browser UI becomes the primary operator and later player surface. New observability features land there.
2. **TUI fate.** Accepted 2026-12-27. Keep a slim TUI as basic server control. New TUI features are disabled unless they relate to world-level controls.
3. **When to start.** Accepted 2026-12-27. Start in parallel with the main pipeline, on a separate branch, with a separate Claude agent.
4. **First web slice.** Accepted 2026-12-27. Operator parity with today’s TUI.
5. **Serving.** Still open. The browser has to load HTML and JavaScript from some HTTP server. Two workable shapes: the simulation server serves the built UI on the same origin as `/snapshot` and `/events` (World Builder already does this at `/ui`); or a separate Vite process serves the UI and the simulation server allows that other origin (CORS), including for the SSE stream.
6. **Charts in the first slice.** Accepted 2026-12-27. Charts stay out of the first slice.
7. **World Builder.** Accepted 2026-12-27. World Builder remains a separate app.

Once decision 5 is ruled, the next spec step is an ADR and a rewrite of `12` / `60` for the web client, then a first handoff. No implementation prompt is included: this note is not a handoff.
