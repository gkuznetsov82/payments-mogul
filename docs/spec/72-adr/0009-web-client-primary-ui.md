# ADR 0009: Web Client as Primary UI

- **Status:** Accepted
- **Date:** 2026-12-27
- **Builds on:** ADR-0001 (SSE), ADR-0006 (bounded client history and server event history)
- **Acceptance:** The owner asked for web-client ideation on 2026-12-27, then ruled decisions 1–7 the same day. Decision 5 was accepted after the serving options were explained: Vite builds the UI; the simulation server serves the build; a separate UI server can be reconsidered later if same-origin serving becomes a nuisance. The owner then ruled that the first slice is TUI parity in one handoff, not a staged split.

## Context

The TUI is the only running operator client. It already needed a bounded history window, section sub-tabs and scope selectors at the size of the default world. Screen specs still ask for filters, hierarchical books, compare modes and drill-down that a character grid cannot carry. Charts are in the mandatory stack and have no TUI host.

The control plane, SSE stream, snapshot and history endpoint are already client-agnostic. `frontend/` is a Vite React starter with Tailwind and Recharts installed. World Builder already serves a built React app from FastAPI.

The owner wants web-client work on a separate branch so it does not congest the main pipeline, including handoff `92`.

## Decision

### Owner decisions (2026-12-27)

1. **The browser UI is the primary operator and later player surface.** New observability features land there.
2. **The TUI stays as basic server control.** New TUI features are disabled unless they relate to world-level controls: Pause, Resume, Next Day, speed, Reload, Shutdown, Reconnect, Exit. Until the web client reaches operator parity, the current TUI views remain so books, pipeline and obligations stay reachable. An engine handoff may show new snapshot fields in views the TUI already has. It does not add TUI sections, filters or workflows.
3. **Web-client work starts in parallel with the main pipeline,** on a separate branch, with a separate Claude agent.
4. **The first web slice is operator parity with today’s TUI.** The owner ruled that this slice is one handoff and can be delivered overnight.
5. **Vite builds the UI. The simulation server serves the build** on the same origin as the API. A Vite dev server is optional for UI editing and is not required for play. Separating the UI onto its own server stays deferred.
6. **Charts stay out of the first slice.**
7. **World Builder remains a separate app.**

### Architect-derived decisions

8. **The web-client branch is `web-client`.** Specs and this ADR land on `main`. Implementation of the web client is committed on `web-client` and is not merged to `main` until the owner says so. The standing no-branching rule remains in force for every other workstream.
9. **Play URL is `GET /`.** Built assets are served under `/ui/`. API routes keep their current paths. When the build is absent, `GET /` returns a short page that names the build command.
10. **The first slice is one handoff:** `93-web-client-handoff.md`. It delivers serving, session, and every operator section the TUI has today.
11. **The web client reads the snapshot the server currently emits.** A field is shown when the snapshot carries it and omitted when it does not, so the client can run before and after handoff `92`.
12. **Ids come from the snapshot.** No vendor, product or Pop id is written into the client.
13. **Session rules match the TUI and ADR-0006.** One stream. Fill history on connect. Join by `seq` and `last_event_seq`. Current state comes from the snapshot. The client does not accumulate balances from events.
14. **Web Exit disconnects this browser session.** It does not reload the world or shut down the server. The page then offers Reconnect.
15. **After handoff `93` is delivered, a later handoff slims the TUI** to world-level controls, status, a short live log and a world summary. That slim-down is not part of `93`.
16. **The simulation server adds no CORS middleware** for this slice. Same origin is the contract.

Normative wording lives in `12-ui-ux-spec.md`, `51-api-contract.md`, `52-realtime-ui-protocol.md`, `60-screen-specs.md`, `62-design-tokens.md`, `70-test-strategy.md` and `71-implementation-roadmap.md`.

## Alternatives considered

- **Keep growing the TUI as the primary client.** Rejected by the owner (decisions 1 and 2).
- **Wait for handoff `92` before starting the web client.** Rejected by the owner (decision 3).
- **A separate Vite or static server with CORS.** Deferred by the owner (decision 5).
- **Merge World Builder into the play UI.** Rejected by the owner (decision 7).
- **Split the first web slice into a shell stage and a later parity stage.** Rejected by the owner on 2026-12-27. The first slice is TUI parity in one handoff.

## Consequences

- **Positive:** the operator surface can grow with the world. The main pipeline keeps moving on `main`.
- **Positive:** local play stays one process and one URL.
- **Tradeoff:** two clients exist until the TUI is slimmed. Snapshot-field display on the TUI is limited to views it already has.
- **Tradeoff:** a UI source change needs a rebuild before the served page updates, unless the optional Vite proxy is used while editing.
- **Tradeoff:** `web-client` must absorb snapshot changes that land on `main`, including ADR-0008, by rebase or merge from `main`.

## Structural exception

The no-branching rule in `CLAUDE.md` is lifted only for web-client implementation on `web-client`. Spec commits stay on `main`. The owner accepted that exception on 2026-12-27 so the main pipeline is not congested.

## Follow-ups

| # | Follow-up | Owner | Status |
|---|---|---|---|
| 1 | Numbered-spec update and parity handoff | Architect | Closed 2026-12-27: chapters updated; handoff `93` ready |
| 2 | Deliver handoff `93` on `web-client` | Claude | Delivered and merged 2026-12-28 (`3825345`). |
| 3 | Slim the TUI after `93` | Architect, then Claude | Unblocked. Handoff not written. |
| 4 | Web filters, closed obligations, merged World / Agents, in-app links | Architect, then Claude | Delivered on `web-client` 2026-12-29 (`e88236f`, `b91f2de`). Not merged. Review accepted. |
| 5 | Neighborhood flow diagram with an adjustable hop count | Architect, then Claude | Delivered on `web-client` 2026-12-30 (`65819ce`, `4a1f1a9`, `b5b6473`). Not merged. Review accepted. |
| 6 | Web gate labels and container kinds | Architect, then Claude | Delivered on `web-client` 2026-12-30 (`d9589ad`, `4387b28`). Merged to `main` 2026-12-30. Review accepted. |
| 7 | Flows focus, canvas, layout, layer names, motion and Open in Flows | Architect, then Claude | Handoff `103` ready 2027-01-01. Not delivered. |
