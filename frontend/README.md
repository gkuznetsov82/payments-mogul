# Payments Mogul web client

The browser UI of the simulation server (ADR-0009, handoff `93`). It is the
primary operator surface: run controls, World, Pipeline, Books, Accounts,
Obligations, Messages and Logs, and Flows (ADR-0011, handoff `95`): a
neighborhood diagram of the parties around one focus, within a hop count the
operator changes while the view is open.

## Play

```bash
cd frontend
npm install
npm run build
```

Then start the simulation server from the repository root and open `/`:

```bash
python dev.py --port 8000
```

The server serves `frontend/dist/index.html` at `GET /` and the built assets
under `/ui/`. The page calls `/snapshot`, `/history/events`, `/events` and the
control endpoints on the same origin. No separate UI server and no CORS are
needed. When `frontend/dist` is absent, `GET /` returns a page that names the
build command.

A change to the UI source needs `npm run build` again before the served page
changes.

## Edit

`npm run dev` starts the optional Vite dev server at `/ui/`. It forwards the
API routes to a simulation server on `http://localhost:8000`
(`vite.config.ts`). Play never requires it.

## Test

```bash
npm test          # Vitest + Testing Library, mocked fetch and EventSource
npm run lint
```

## Layout

```
src/
  session/session.ts   connection, history fill, seq join, reconnect, window, Older / Live, commands
  session/context.tsx  React binding of the session
  format.ts            counts, amounts, event lines, detail-pane text
  scope.ts             selector options built from the snapshot
  filters.ts           filter rules of every view; which detail-pane fields are links
  flows.ts             the neighborhood graph, stocks and flows of the committed tick
  nav.ts               sections (keys 1–8; 8 is Flows) and sub-tabs
  components/          run strip, lifecycle banner, selectable list, detail pane, windowed list,
                       filter bar, in-app link
  sections/            World, Pipeline, Books, Accounts, Obligations, Messages, Logs, Flows
                       (sections/Flows.tsx: focus, hop control, layers, the diagram)
  test/harness.ts      mocked server and stream for tests
```

Rules the client keeps:

- Current state comes from the snapshot. Balances, obligations and ledger
  totals are never accumulated from events.
- No vendor, product or Pop id is written into the client. Selectors are built
  from the snapshot.
- A snapshot field is shown when present and omitted when absent.
- Payload text is rendered as text, never as markup.
- While no stream is live, run-strip commands, gate commands, obligation actions and
  Older are disabled. Exit and Reconnect stay available.
- A filter hides rows. It sends no request and changes no total. Closed obligations are
  read from retained history; open ones come from the snapshot.
- A link is in-app navigation resolved from the snapshot, never a new page.
- The Flows diagram's stocks are the latest snapshot and its flows are the held events of
  that snapshot's committed tick. Nothing is summed across ticks and no state between
  ticks is drawn. Focus, hop count and layers are client state, never a command.
- The client generates no economic intent. It sends only the control, gate and
  operator-action commands of spec `51`.
