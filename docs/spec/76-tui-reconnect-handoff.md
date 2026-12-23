# TUI Manual Reconnect Handoff

**Status:** Ready for implementation
**Binding level:** Process-binding handoff; behavior is governed by chapters `12`, `51`, `52` and `60`.

## Problem

After a server shutdown with `will_restart=false`, the TUI retries a few times, shows "Reconnect halted after bounded retries", and stops. The only way to connect to a restarted server is to exit and relaunch the client.

## Scope

Client only: `client/tui.py` and `tests/test_tui.py`. No engine or API changes.

Read first:

- `52-realtime-ui-protocol.md` §Manual reconnect
- `60-screen-specs.md` — Text client reconnect
- `12-ui-ux-spec.md` — Reconnect client
- `51-api-contract.md` — Client session reconnect

## Notes on the current client

- `_sse_worker` leaves its loop once `_offline` is set, so reconnect has to start it again. It must still be the only one running.
- `_offline` is also how `action_exit_client` stops the loop. Exit must keep working during any reconnect state.
- The stream client uses `timeout=None`, which leaves the connect phase unbounded.
- Errors are suppressed once `server_shutdown` has been received; a manual attempt still has to log why it failed.
- `_reset_world_state` already exists for clearing accumulated state.

## Acceptance criteria

1. From the offline state, both the button and `Ctrl+O` connect to a restarted server without relaunching the TUI.
2. With the server still down, a manual attempt logs the failure, keeps existing logs, and ends in "server offline" again after the bounded retries.
3. During a retry countdown, a manual request connects immediately.
4. Repeated presses, or presses while connected, never create a second stream or retry loop.
5. After reconnecting following `server_shutdown`, no data from the previous server session remains.
6. The button is hidden while connected, and the run-controls strip is unchanged at `120x36`.
7. Tests cover criteria 1–6.
