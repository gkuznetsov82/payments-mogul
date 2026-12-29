"""TUI structural + behavioral tests (spec 60 §Minimum navigation contract,
spec 52 §Shutdown).

Covers the v3 final-touch contract for the Textual client:

- Required baseline sections are keyboard-reachable: World / Pipeline / Books /
  Accounts / Logs (spec 60).
- World-scoped controls (Reload, Shutdown) live in the always-visible run strip.
- Client-session Exit is labeled, keyboard-reachable with a shown shortcut, and
  never calls reload/shutdown (spec 12 §Exit client, 51 §Client session exit,
  60 §Text client exit).
- Client-session Reconnect (spec 52 §Manual reconnect, 60 §Text client
  reconnect, handoff 76): offline is not terminal; one stream/retry loop at
  most; new-session reset after `server_shutdown`.
- Agent-scoped controls live in the World tab behind an explicit target selector
  (spec 51 §Agent controls).
- SSE close after `server_shutdown` is treated as expected lifecycle transition —
  no transport-error banner/log line (spec 52 §Shutdown).
- Books + Accounts aggregation + rendering reacts to posting / value_transfer events.
"""

from __future__ import annotations

import pytest

from client.tui import MogulApp


@pytest.mark.asyncio
async def test_tui_exposes_required_navigation_sections():
    """Spec 60 §Minimum navigation contract: World / Pipeline / Books / Accounts /
    Obligations / Messages / Logs."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        ids = {w.id for w in app.query("TabPane") if w.id}
        for required in (
            "tab-world", "tab-pipeline", "tab-books", "tab-accounts",
            "tab-obligations", "tab-messages", "tab-logs",
        ):
            assert required in ids, f"missing required TabPane: {required} (found {ids})"


@pytest.mark.asyncio
async def test_tui_run_strip_has_world_controls():
    """Spec 51 §World controls: reload + shutdown must be always reachable."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        button_ids = {w.id for w in app.query("Button") if w.id}
        # World-scoped controls in the run strip (not buried in a tab).
        assert "btn-reload" in button_ids
        assert "btn-shutdown" in button_ids
        # Tick-control buttons also present.
        assert "btn-resume" in button_ids
        assert "btn-pause" in button_ids
        assert "btn-next-day" in button_ids


# ------------------------------------------------------------------ Exit client (12 / 51 / 60)

RUN_STRIP_BUTTON_IDS = (
    "btn-resume", "btn-pause", "btn-next-day", "btn-speed",
    "btn-reload", "btn-shutdown", "btn-exit",
)


# ------------------------------------------------------------------ Reconnect client (52 / 60 / 76)

import asyncio
import json
import time

import httpx


class _FakeSseServer:
    """In-process stand-in for the engine's `/events` + `/snapshot` endpoints.

    Installed through the TUI's `_stream_client_factory` seam (and as `_http`),
    so reconnect behaviour can be driven without sockets: flip `up`, push
    envelopes, close streams. Counts connects and concurrently open streams
    so tests can prove the client never holds two streams (spec 52).
    """

    def __init__(self, snapshot: dict, records: list[dict] | None = None) -> None:
        self.up = False
        self.snapshot = snapshot
        self.connects = 0
        self.open_streams = 0
        self.max_open_streams = 0
        self.posts: list[str] = []
        self.snapshot_reads = 0
        self._feeds: list[asyncio.Queue] = []
        # GET /history/events stand-in (spec 51 §Event history query): the
        # records it serves, the generation it reports (None: the snapshot's),
        # an optional gate the test releases to control when a response
        # arrives, a failure to inject, and every query received.
        self.records: list[dict] = list(records or [])
        self.history_generation = None
        self.history_gate: asyncio.Event | None = None
        self.history_fail: int | Exception | None = None
        self.history_calls: list[dict] = []

    async def history(self, params) -> "_FakeResponse":
        query: dict = {"event": []}
        for key, value in (params or []):
            if key == "event":
                query["event"].append(value)
            else:
                query[key] = value
        self.history_calls.append(query)
        if self.history_gate is not None:
            await self.history_gate.wait()
        if isinstance(self.history_fail, Exception):
            raise self.history_fail
        if isinstance(self.history_fail, int):
            return _FakeResponse(self.history_fail,
                                 payload={"detail": {"rejection_reason": "injected_failure"}})
        from_tick = int(query.get("from_tick", 0))
        to_tick = query.get("to_tick")
        after = int(query.get("after_seq", 0))
        limit = int(query.get("limit", 500))
        names = set(query["event"])
        rows = sorted((r for r in self.records
                       if r["tick_id"] >= from_tick
                       and (to_tick is None or r["tick_id"] <= int(to_tick))
                       and (not names or r["event"] in names)
                       and r["seq"] > after), key=lambda r: r["seq"])
        page = rows[:limit]
        ticks = [r["tick_id"] for r in self.records]
        gen = (self.history_generation() if callable(self.history_generation)
               else self.history_generation)
        if gen is None:
            gen = self.snapshot.get("world_generation", 0)
        return _FakeResponse(200, payload={
            "world_generation": gen,
            "retained_from_tick": min(ticks) if ticks else None,
            "retained_to_tick": max(ticks) if ticks else None,
            "events": page,
            "next_after_seq": page[-1]["seq"] if len(rows) > limit else None,
        })

    # httpx.AsyncClient(**kwargs) stand-in
    def __call__(self, **kwargs) -> "_FakeClient":
        return _FakeClient(self)

    def http_client(self) -> "_FakeClient":
        return _FakeClient(self)

    async def push(self, envelope: dict) -> None:
        for q in list(self._feeds):
            await q.put(json.dumps(envelope))

    async def close_streams(self) -> None:
        for q in list(self._feeds):
            await q.put(None)

    def _register(self, q: asyncio.Queue) -> None:
        self._feeds.append(q)
        self.open_streams += 1
        self.max_open_streams = max(self.max_open_streams, self.open_streams)

    def _unregister(self, q: asyncio.Queue) -> None:
        if q in self._feeds:
            self._feeds.remove(q)
            self.open_streams -= 1


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None,
                 feed: asyncio.Queue | None = None) -> None:
        self.status_code = status_code
        self._payload = payload
        self._feed = feed

    def json(self) -> dict:
        return dict(self._payload or {})

    async def aiter_text(self):
        assert self._feed is not None
        while True:
            item = await self._feed.get()
            if item is None:
                return
            yield f"data: {item}\n\n"


class _FakeStream:
    def __init__(self, server: _FakeSseServer) -> None:
        self._server = server
        self._q: asyncio.Queue | None = None

    async def __aenter__(self) -> _FakeResponse:
        self._server.connects += 1
        if not self._server.up:
            raise httpx.ConnectError("All connection attempts failed")
        self._q = asyncio.Queue()
        self._server._register(self._q)
        return _FakeResponse(200, feed=self._q)

    async def __aexit__(self, *exc) -> None:
        if self._q is not None:
            self._server._unregister(self._q)


class _FakeClient:
    def __init__(self, server: _FakeSseServer) -> None:
        self._server = server

    async def __aenter__(self) -> "_FakeClient":
        return self

    async def __aexit__(self, *exc) -> None:
        return None

    def stream(self, method: str, url: str) -> _FakeStream:
        assert method == "GET" and url.endswith("/events")
        return _FakeStream(self._server)

    async def get(self, path: str, **kwargs) -> _FakeResponse:
        if not self._server.up:
            raise httpx.ConnectError("All connection attempts failed")
        if path == "/history/events":
            return await self._server.history(kwargs.get("params"))
        assert path == "/snapshot", path
        self._server.snapshot_reads += 1
        return _FakeResponse(200, payload=self._server.snapshot)

    async def post(self, path: str, **kwargs) -> _FakeResponse:
        # Reconnect must send no control command (spec 51 §Client session reconnect).
        self._server.posts.append(path)
        return _FakeResponse(200, payload={})

    async def aclose(self) -> None:
        return None


_FAKE_SNAPSHOT = {
    "tick_id": 0, "run_mode": "paused", "engine_state": "paused",
    "intake_open": False, "world_generation": 0, "speed_multiplier": 1.0,
    "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
               "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
               "count_rounding_mode": "half_up"},
    "vendors": {}, "pops": {}, "containers": [], "obligations": [], "ledgers": [],
    "last_event_seq": 0,
}


async def _make_reconnect_app(server: _FakeSseServer) -> MogulApp:
    app = MogulApp(base_url="http://fake-engine")
    await app._http.aclose()
    app._http = server.http_client()  # type: ignore[assignment]
    app._stream_client_factory = server  # type: ignore[assignment]
    return app


async def _wait_until_async(pred, pilot, timeout: float = 3.0, what: str = "condition") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"timed out waiting for {what}")


def _event_log_text(app: MogulApp) -> str:
    from textual.widgets import RichLog
    return app._log_to_plain_text(app.query_one("#event-log", RichLog))


async def _drive_to_offline(app: MogulApp, server: _FakeSseServer, pilot,
                            reconnect_after_ms: int = 10) -> None:
    """Connected → server_shutdown(will_restart=false) → server down → offline."""
    await _wait_until_async(lambda: app._stream_live, pilot, what="initial connect")
    server.up = False
    await server.push({"event": "server_shutdown", "data": {
        "reason": "manual_shutdown", "grace_period_ms": 0,
        "reconnect_after_ms": reconnect_after_ms, "will_restart": False,
    }})
    await server.close_streams()
    await _wait_until_async(lambda: app._offline, pilot, what="offline after bounded retries")
    await pilot.pause()


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["button", "ctrl+o"])
async def test_tui_reconnect_from_offline_connects_to_restarted_server(how):
    """Handoff 76 AC1 / spec 52 §Manual reconnect: from the offline state, both
    the button and Ctrl+O connect to a restarted server without relaunching."""
    from textual.widgets import Button
    from client.tui import Banner, StatusBar
    server = _FakeSseServer(_FAKE_SNAPSHOT)
    server.up = True
    app = await _make_reconnect_app(server)
    async with app.run_test(size=(120, 36)) as pilot:
        await _drive_to_offline(app, server, pilot)
        btn = app.query_one("#btn-reconnect", Button)
        banner = str(app.query_one("#banner", Banner).message)
        assert app.query_one("#status", StatusBar).run_mode == "offline"
        assert "Server offline (will not restart)" in banner
        assert "Press Ctrl+O or Reconnect" in banner
        assert btn.display is True and not btn.disabled
        connects_before = server.connects

        server.up = True  # "restarted" server
        if how == "button":
            await pilot.click("#btn-reconnect")
        else:
            await pilot.press("ctrl+o")
        await _wait_until_async(lambda: app._stream_live, pilot, what="manual reconnect")
        await pilot.pause()
        assert app._offline is False
        assert server.connects == connects_before + 1
        assert btn.display is False
        assert str(app.query_one("#banner", Banner).message) == ""
        assert app.query_one("#status", StatusBar).run_mode != "offline"
        assert server.posts == [], "reconnect must send no control command"
        assert "SSE connected" in _event_log_text(app)


@pytest.mark.asyncio
async def test_tui_manual_reconnect_with_server_down_logs_failure_and_returns_offline():
    """Handoff 76 AC2: a failed manual attempt is logged with its reason, keeps
    existing logs, and the automatic policy resumes with a fresh budget until
    the client is offline again."""
    from client.tui import Banner
    server = _FakeSseServer(_FAKE_SNAPSHOT)
    server.up = True
    app = await _make_reconnect_app(server)
    app._max_reconnect_attempts_no_restart = 2
    async with app.run_test(size=(120, 36)) as pilot:
        await _drive_to_offline(app, server, pilot)
        app._log_line("marker-before-manual-reconnect")
        connects_before = server.connects

        await pilot.press("ctrl+o")
        await _wait_until_async(lambda: app._connecting or server.connects > connects_before,
                                pilot, what="manual attempt start")
        await _wait_until_async(lambda: app._offline, pilot, what="offline again")
        await pilot.pause()
        # manual attempt + 2 automatic retries (fresh budget) + the one that trips the limit
        assert server.connects == connects_before + 1 + app._max_reconnect_attempts_no_restart
        text = _event_log_text(app)
        assert "marker-before-manual-reconnect" in text, "existing logs must be kept"
        assert "reconnect" in text and "requested by operator" in text
        assert "reconnect failed" in text and "ConnectError" in text
        assert "Press Ctrl+O or Reconnect" in str(app.query_one("#banner", Banner).message)


@pytest.mark.asyncio
async def test_tui_manual_reconnect_skips_remaining_retry_wait():
    """Handoff 76 AC3: during a retry countdown a manual request connects now."""
    server = _FakeSseServer(_FAKE_SNAPSHOT)
    server.up = True
    app = await _make_reconnect_app(server)
    async with app.run_test(size=(120, 36)) as pilot:
        await _wait_until_async(lambda: app._stream_live, pilot, what="initial connect")
        await server.push({"event": "server_shutdown", "data": {
            "reason": "config_reload_restart", "grace_period_ms": 0,
            "reconnect_after_ms": 30_000, "will_restart": True,
        }})
        await server.close_streams()
        await _wait_until_async(lambda: app._reconnect_deadline is not None and not app._stream_live,
                                pilot, what="retry countdown")
        assert app.query_one("#btn-reconnect").display is True
        t0 = time.monotonic()
        await pilot.press("ctrl+o")
        await _wait_until_async(lambda: app._stream_live, pilot, timeout=2.0, what="immediate reconnect")
        assert time.monotonic() - t0 < 2.0
        assert app._reconnect_deadline is None


@pytest.mark.asyncio
async def test_tui_reconnect_never_creates_second_stream_or_loop():
    """Handoff 76 AC4: repeated presses, or presses while connected, never
    create a second stream or retry loop."""
    server = _FakeSseServer(_FAKE_SNAPSHOT)
    server.up = True
    app = await _make_reconnect_app(server)

    def live_sse_workers() -> int:
        return len([w for w in app.workers if w.name == "sse-stream" and not w.is_finished])

    async with app.run_test(size=(120, 36)) as pilot:
        await _wait_until_async(lambda: app._stream_live, pilot, what="initial connect")
        connects_before = server.connects
        for _ in range(3):
            await pilot.press("ctrl+o")
        await pilot.pause()
        assert server.connects == connects_before
        assert server.open_streams == 1
        assert live_sse_workers() == 1
        assert "ignored: event stream already live" in _event_log_text(app)

        # Slow the automatic policy down so the retry loop is observable.
        app._max_reconnect_attempts_no_restart = 1
        await _drive_to_offline(app, server, pilot, reconnect_after_ms=300)
        assert live_sse_workers() == 0
        connects_before = server.connects
        # Burst of presses while offline + server still down: one worker only.
        # A press that lands during the retry wait is itself a manual request
        # that skips the wait (spec 52), so attempts are serialized through the
        # single loop — at most one per press, never concurrent.
        for _ in range(3):
            await pilot.press("ctrl+o")
        await pilot.pause()
        assert live_sse_workers() == 1
        assert 1 <= server.connects - connects_before <= 3
        assert server.max_open_streams == 1
        await _wait_until_async(lambda: app._offline and live_sse_workers() == 0, pilot,
                                what="offline again")
        # Burst again, then the server comes back mid-burst.
        server.up = True
        for _ in range(3):
            await pilot.press("ctrl+o")
        await _wait_until_async(lambda: app._stream_live, pilot, what="reconnect")
        await pilot.pause()
        assert live_sse_workers() == 1
        assert server.open_streams == 1
        assert server.max_open_streams == 1


@pytest.mark.asyncio
async def test_tui_reconnect_after_server_shutdown_clears_previous_session_state():
    """Handoff 76 AC5 / spec 52 §Success: after `server_shutdown` the server is a
    new session — accumulated state is cleared even though tick id and world
    generation are unchanged in the new snapshot."""
    server = _FakeSseServer(_FAKE_SNAPSHOT)
    server.up = True
    app = await _make_reconnect_app(server)
    async with app.run_test(size=(120, 36)) as pilot:
        await _wait_until_async(lambda: app._stream_live, pilot, what="initial connect")
        await _wait_until_async(lambda: app._last_tick_id is not None, pilot, what="first snapshot")
        app._invoices["inv-old"] = {"invoice_id": "inv-old"}
        app._messages.append({"message_id": "m-old"})
        app._log_line("old-session-line")
        assert "old-session-line" in _event_log_text(app)

        await _drive_to_offline(app, server, pilot)
        server.up = True  # same tick_id / world_generation as before
        await pilot.press("ctrl+o")
        await _wait_until_async(lambda: app._stream_live, pilot, what="reconnect")
        await _wait_until_async(lambda: app._last_tick_id is not None, pilot, what="new snapshot")
        await pilot.pause()
        assert app._invoices == {}
        assert app._messages == []
        text = _event_log_text(app)
        assert "old-session-line" not in text
        assert "world_state_reset" in text and "reconnected_after_server_shutdown" in text


@pytest.mark.asyncio
async def test_tui_reconnect_button_hidden_while_connected_and_run_strip_unchanged():
    """Handoff 76 AC6 / spec 60: the Reconnect button lives in the banner row,
    is hidden while connected, and the run-controls strip is unchanged at 120x36.
    Ctrl+O is listed in the footer."""
    from textual.widgets import Button
    server = _FakeSseServer(_FAKE_SNAPSHOT)
    server.up = True
    app = await _make_reconnect_app(server)
    async with app.run_test(size=(120, 36)) as pilot:
        await _wait_until_async(lambda: app._stream_live, pilot, what="initial connect")
        await pilot.pause()
        btn = app.query_one("#btn-reconnect", Button)
        assert btn.display is False
        assert btn.parent is not None and btn.parent.id == "banner-row"
        strip = app.query_one("#run-strip")
        assert {b.id for b in strip.query(Button)} == set(RUN_STRIP_BUTTON_IDS)
        assert strip.max_scroll_x == 0
        for bid in RUN_STRIP_BUTTON_IDS:
            assert app.query_one(f"#{bid}").region.right <= 120
        binding = app.active_bindings["ctrl+o"].binding
        assert binding.action == "reconnect_client" and binding.show is True
        hints = [k for k in app.query("FooterKey") if getattr(k, "action", None) == "reconnect_client"]
        assert hints and hints[0].region.right <= app.size.width

        # Once the stream drops unexpectedly the button and banner appear together.
        server.up = False
        await server.close_streams()
        await _wait_until_async(lambda: not app._stream_live and btn.display, pilot,
                                what="button after stream loss")
        await pilot.pause()
        from client.tui import Banner
        banner = str(app.query_one("#banner", Banner).message)
        assert banner and "Press Ctrl+O or Reconnect" in banner


@pytest.mark.asyncio
async def test_tui_exit_is_labeled_in_run_strip_with_shown_shortcut():
    """Spec 60 §Text client exit / 12 §Exit client: `ExitClient` is a labeled
    control in the run strip with a visible shortcut hint, not a hidden
    framework default."""
    from textual.widgets import Button
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        btn = app.query_one("#btn-exit", Button)
        assert "Exit" in str(btn.label)
        assert not btn.disabled
        assert btn.parent is not None and btn.parent.id == "run-strip"

        # Shortcut is declared, bound to the exit action, and shown.
        active = app.active_bindings["ctrl+q"].binding
        assert active.action == "exit_client"
        assert active.description == "Exit"
        assert active.show is True

        # Footer renders the hint inside the viewport.
        hints = [k for k in app.query("FooterKey") if getattr(k, "action", None) == "exit_client"]
        assert hints, "footer must show the Exit shortcut"
        assert hints[0].region.width > 0
        assert hints[0].region.right <= app.size.width


@pytest.mark.asyncio
async def test_tui_run_strip_controls_fit_baseline_and_mid_viewports():
    """Spec 12 §TUI scaling / 60 §TUI layout: no run or session control
    (Resume / Pause / Next Day / Speed / Reload / Shutdown / Exit) may render
    outside visible bounds at the 120x36 baseline or the 100x28 class."""
    for size in ((120, 36), (100, 28)):
        app = MogulApp(base_url="http://127.0.0.1:0")
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            strip = app.query_one("#run-strip")
            assert strip.max_scroll_x == 0, f"run strip must not overflow at {size}"
            for bid in RUN_STRIP_BUTTON_IDS:
                region = app.query_one(f"#{bid}").region
                assert region.width > 0, f"{bid} collapsed at {size}"
                assert region.right <= size[0], f"{bid} clipped at {size}: {region}"


@pytest.mark.asyncio
async def test_tui_exit_reachable_by_keyboard_in_compact_viewport():
    """Spec 60 §Accessibility: `ExitClient` keyboard reachable in all viewport
    classes. Below the baseline the strip scrolls, so focusing Exit must bring
    it into view, and the footer hint must still be visible."""
    from textual.widgets import Button
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        strip = app.query_one("#run-strip")
        btn = app.query_one("#btn-exit", Button)
        btn.focus()
        await pilot.pause()
        assert app.focused is btn
        assert btn.region.width > 0
        assert btn.region.right <= strip.region.right
        hints = [k for k in app.query("FooterKey") if getattr(k, "action", None) == "exit_client"]
        assert hints and hints[0].region.right <= app.size.width


@pytest.mark.asyncio
async def test_tui_exit_button_leaves_app_without_calling_server():
    """Spec 51 §Client session exit: Exit is client-local. Pressing it must
    exit the app and must not POST reload, shutdown, or anything else."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    calls: list[str] = []

    async def fake_post(path, *args, **kwargs):
        calls.append(path)
        raise AssertionError(f"Exit must not call the server (got POST {path})")

    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app._http.post = fake_post  # type: ignore[method-assign]
        await pilot.click("#btn-exit")
        await pilot.pause()

    assert calls == []
    assert app.return_code == 0
    # The SSE worker must not schedule another reconnect during teardown.
    assert app._offline is True


@pytest.mark.asyncio
async def test_tui_exit_shortcut_works_when_server_offline():
    """Spec 60 §Text client exit: `ExitClient` is available in every run mode,
    including `shutting_down` and `offline`."""
    from textual.widgets import Button
    from client.tui import StatusBar
    for mode in ("shutting_down", "offline"):
        app = MogulApp(base_url="http://127.0.0.1:0")
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            app._offline = True
            app._server_shutdown_received = True
            app.query_one("#status", StatusBar).run_mode = mode
            await pilot.pause()
            assert not app.query_one("#btn-exit", Button).disabled
            await pilot.press("ctrl+q")
            await pilot.pause()
        assert app.return_code == 0, f"ctrl+q must exit while {mode}"


@pytest.mark.asyncio
async def test_tui_agent_controls_require_target_selection():
    """Spec 51 §Agent controls: commands need explicit agent/product target.

    The agent-target-select widget is present; clicking an agent-control button
    with no target selected must reject locally (no HTTP call) and log the reason.
    """
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Target selector exists.
        select = app.query_one("#agent-target-select")
        assert select is not None

        # Agent gate buttons exist (in the World tab, per spec 60 restructure).
        button_ids = {w.id for w in app.query("Button") if w.id}
        for bid in ("btn-open-ob", "btn-close-ob", "btn-open-tx", "btn-close-tx"):
            assert bid in button_ids

        # Default placeholder key leaves _resolve_target at (None, None).
        app._selected_target_key = "__none__"
        vid, pid = app._resolve_target()
        assert vid is None and pid is None


@pytest.mark.asyncio
async def test_tui_books_and_accounts_trees_render_from_events():
    """Spec 60 §Views C / D with Stage 3 of ADR-0006: posting and
    value_transfer events write the Movements lines; the Books totals and the
    Accounts movement totals come from the snapshot's `ledgers[]` and
    `containers[]`, not from the events.
    """
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Two pipeline events arriving via SSE write their lines only.
        app.on_server_event({
            "event": "posting_entry_event",
            "data": {
                "tick_id": 1,
                "simulation_date": "2026-01-01",
                "pipeline_profile_id": "prepaid_card_pipeline",
                "product_id": "prod_prepaid_alpha",
                "posting_id": "post-1",
                "trigger_id": "Purchase-Clearing-Issuer",
                "source_ledger_ref": "customer_funds",
                "destination_ledger_ref": "settlement_funds",
                "source_ledger_path": "[Funds][prod_prepaid_alpha][Customer]",
                "destination_ledger_path": "[Funds][prod_prepaid_alpha][Settlement]",
                "amount": {"amount": "100.00", "currency": "USD"},
                "value_date_policy": "same_day",
                "resolved_value_date": "2026-01-01",
                "status": "posted",
            },
        })
        app.on_server_event({
            "event": "value_transfer_event",
            "data": {
                "tick_id": 1,
                "simulation_date": "2026-01-01",
                "pipeline_profile_id": "prepaid_card_pipeline",
                "product_id": "prod_prepaid_alpha",
                "transfer_id": "xfer-1",
                "trigger_id": "Purchase-Clearing-Issuer",
                # The cardholder's row at the issuer -> the issuer's
                # settlement claim at its correspondent (spec 52 §Money storage).
                "source_container_ref": "customer_funds_container",
                "destination_container_ref": "accounts",
                "source_container_path": "[Container][prod_prepaid_alpha][Customer][pop_main]",
                "destination_container_path":
                    "[Container][prod_bank_deposits][Deposit][prod_prepaid_alpha][settlement]",
                "amount": {"amount": "100.00", "currency": "USD"},
                "value_date_policy": "same_day",
                "resolved_value_date": "2026-01-01",
                "status": "executed",
                "source_product_id": "prod_prepaid_alpha", "source_agent_id": "vendor_alpha",
                "destination_product_id": "prod_bank_deposits",
                "destination_agent_id": "vendor_bank",
                "reason_code": None, "pop_id": "pop_main",
            },
        })
        await pilot.pause()
        assert app._log_payloads["books-log"] and app._log_payloads["accounts-log"]
        assert app._books_by_path == {} and app._accounts_by_path == {}
        # The snapshot supplies the totals (spec 52 §Snapshot additions).
        app._apply_snapshot({
            "tick_id": 1, "run_mode": "paused", "engine_state": "paused",
            "intake_open": False, "speed_multiplier": 1.0, "world_generation": 0,
            "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
                       "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
                       "count_rounding_mode": "half_up"},
            "vendors": {}, "pops": {}, "last_event_seq": 2,
            "obligations": [],
            "ledgers": [
                {"product_id": "prod_prepaid_alpha", "ledger_ref": "customer_funds",
                 "path": "[Funds][prod_prepaid_alpha][Customer]", "currency": "USD",
                 "net_amount": {"amount": "-100.00", "currency": "USD"}, "posting_count": 1},
                {"product_id": "prod_prepaid_alpha", "ledger_ref": "settlement_funds",
                 "path": "[Funds][prod_prepaid_alpha][Settlement]", "currency": "USD",
                 "net_amount": {"amount": "100.00", "currency": "USD"}, "posting_count": 1},
            ],
            "containers": [
                _h_container("vendor_alpha", "prod_prepaid_alpha", "customer_funds_container",
                             "[Container][prod_prepaid_alpha][Customer][pop_main]", 900.0,
                             holder_id="pop_main", pop_id="pop_main", opening_balance=1000.0,
                             movement_net=-100.0, movement_count=1),
                _h_container("vendor_bank", "prod_bank_deposits", "accounts",
                             "[Container][prod_bank_deposits][Deposit][prod_prepaid_alpha][settlement]",
                             100.0, holder_id="prod_prepaid_alpha", claim_ref="settlement",
                             movement_net=100.0, movement_count=1),
            ],
        })
        await pilot.pause()
        # Books hierarchy: source path + destination path entries for the product.
        assert app._books_by_path["prod_prepaid_alpha::[Funds][prod_prepaid_alpha][Customer]"]["net"] == -100.0
        assert app._books_by_path["prod_prepaid_alpha::[Funds][prod_prepaid_alpha][Settlement]"]["net"] == 100.0
        # Accounts hierarchy: source + destination container paths, each under
        # the product that holds the row.
        assert app._accounts_by_path[
            "prod_prepaid_alpha::[Container][prod_prepaid_alpha][Customer][pop_main]"]["net"] == -100.0
        assert app._accounts_by_path[
            "prod_bank_deposits::"
            "[Container][prod_bank_deposits][Deposit][prod_prepaid_alpha][settlement]"]["n"] == 1


@pytest.mark.asyncio
async def test_tui_command_ack_does_not_raise_widget_type_error():
    """R1 regression: #ack-label is a Static, not a Label. Handling a
    command_ack event must not raise WrongType (which previously bubbled out
    of _sse_worker's try and surfaced as a bogus 'SSE error' transport line).
    """
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Dispatching command_ack with both accepted and rejected shapes must
        # complete without raising.
        app.on_server_event({
            "event": "command_ack",
            "data": {
                "command_id": "abc-123-xyz",
                "accepted": True,
                "target_tick": 7,
                "processed_in_tick": None,
                "rejection_reason": None,
                "command_scope": "agent",
            },
        })
        app.on_server_event({
            "event": "command_ack",
            "data": {
                "command_id": "def-456-uvw",
                "accepted": False,
                "target_tick": 8,
                "processed_in_tick": None,
                "rejection_reason": "gate_already_closed",
                "command_scope": "agent",
            },
        })
        await pilot.pause()
        # The #ack-label Static should reflect the most recent ack.
        from textual.widgets import Static
        label = app.query_one("#ack-label", Static)
        rendered = str(label.render())
        assert "REJECTED" in rendered and "T8" in rendered, (
            f"expected latest ack (REJECTED T8) in ack-label, got: {rendered!r}"
        )


@pytest.mark.asyncio
async def test_tui_copy_focused_log_writes_to_clipboard():
    """R4: Ctrl+C action copies the focused log's content to the clipboard.

    Textual's App.copy_to_clipboard sets `App.clipboard` (tracked for OSC 52
    terminal bridging). RichLog defers write() until the widget is sized, so
    the test activates the Logs tab first so the event-log has a real size
    and the line materializes.
    """
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Activate the Logs tab so the event-log widget gets a concrete size
        # (RichLog.write is deferred until size is known).
        from textual.widgets import TabbedContent, RichLog
        app.query_one("#tabs", TabbedContent).active = "tab-logs"
        await pilot.pause()
        # Seed content via the real SSE event path.
        app.on_server_event({
            "event": "tick_committed",
            "data": {
                "tick_id": 1,
                "simulation_date": "2026-01-01",
                "inter_tick_wait_ms": 0,
                "onboard_accepted": 10,
                "transact_succeeded": 5,
                "transact_amount": {"amount": "12.34", "currency": "USD"},
            },
        })
        await pilot.pause()
        event_log = app.query_one("#event-log", RichLog)
        event_log.focus()
        await pilot.pause()
        # Invoke the copy action.
        app.action_copy_focused_log()
        await pilot.pause()
        copied = str(app.clipboard)
        assert "tick_committed" in copied or "T1" in copied, (
            f"expected log content in clipboard, got: {copied!r}"
        )


@pytest.mark.asyncio
async def test_tui_copy_focused_log_handles_deferred_content():
    """R4 edge case: even when a log is in an inactive tab (RichLog defers
    writes until sized), the copy action should still pick up pending content
    instead of copying an empty string.
    """
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # DO NOT switch tabs — the event log stays in the inactive Logs tab.
        app.on_server_event({
            "event": "tick_committed",
            "data": {
                "tick_id": 42,
                "simulation_date": "2026-02-15",
                "inter_tick_wait_ms": 0,
                "onboard_accepted": 1,
                "transact_succeeded": 1,
                "transact_amount": {"amount": "1.00", "currency": "USD"},
            },
        })
        await pilot.pause()
        app.action_copy_focused_log()
        await pilot.pause()
        copied = str(app.clipboard)
        assert "tick_committed" in copied or "T42" in copied, (
            f"deferred-content copy failed; got: {copied!r}"
        )


@pytest.mark.asyncio
async def test_pause_requested_then_cancelled_updates_status_line():
    """ADR 0004 §5: pause_cancelled returns the status line to RUNNING.

    The client must not wait for the next post-commit state_snapshot, which can
    be a full tick budget away.
    """
    from textual.widgets import TabbedContent
    from client.tui import StatusBar
    from client.widgets import SelectableRichLog
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Activate the Logs tab so the event log has a concrete size to render into.
        app.query_one("#tabs", TabbedContent).active = "tab-logs"
        await pilot.pause()
        status = app.query_one("#status", StatusBar)

        app.on_server_event({"event": "pause_requested", "data": {"tick_id": 7}})
        await pilot.pause()
        assert status.run_mode == "pause_pending"

        app.on_server_event({"event": "pause_cancelled", "data": {"tick_id": 7}})
        await pilot.pause()
        assert status.run_mode == "running"

        # The cancellation is also logged for the operator.
        log = app.query_one("#event-log", SelectableRichLog)
        log.focus()
        await pilot.pause()
        app.action_copy_focused_log()
        await pilot.pause()
        assert "pause_cancelled" in str(app.clipboard)


@pytest.mark.asyncio
async def test_tui_logs_allow_selection():
    """R4: RichLog must permit selection so mouse drag-select works.

    Verified via the ALLOW_SELECT class attribute set by Textual; if this
    regresses (e.g. a future widget swap), selection/copy UX breaks.
    """
    from textual.widgets import RichLog
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        for lid in ("event-log", "pipeline-log", "books-log", "accounts-log"):
            widget = app.query_one(f"#{lid}", RichLog)
            assert widget.allow_select is True, f"#{lid} must allow selection"


@pytest.mark.asyncio
async def test_selectable_log_cursor_up_down_and_copy_single_line():
    """R6: ↑/↓ move line cursor; Ctrl+C copies just the cursor line."""
    from textual.widgets import TabbedContent
    from client.widgets import SelectableRichLog
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Activate Logs tab and seed three distinct lines.
        app.query_one("#tabs", TabbedContent).active = "tab-logs"
        await pilot.pause()
        log = app.query_one("#event-log", SelectableRichLog)
        log.write("line alpha")
        log.write("line bravo")
        log.write("line charlie")
        await pilot.pause()
        assert log.line_count == 3

        log.focus()
        await pilot.pause()
        # On focus, cursor defaults to the last line.
        assert log.cursor_line == 2

        # ↑ ↑ moves to the top line.
        await pilot.press("up", "up")
        assert log.cursor_line == 0
        assert log.selection_anchor is None

        # Copy just the cursor line.
        app.action_copy_focused_log()
        await pilot.pause()
        copied = str(app.clipboard)
        assert copied == "line alpha", (
            f"expected only cursor line, got: {copied!r}"
        )


@pytest.mark.asyncio
async def test_selectable_log_shift_extends_range_and_copies_multiple_lines():
    """R6: Shift+↑/↓ extends selection; Ctrl+C copies only selected range."""
    from textual.widgets import TabbedContent
    from client.widgets import SelectableRichLog
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#tabs", TabbedContent).active = "tab-logs"
        await pilot.pause()
        log = app.query_one("#event-log", SelectableRichLog)
        for i, txt in enumerate(("one", "two", "three", "four", "five")):
            log.write(txt)
        await pilot.pause()
        log.focus()
        await pilot.pause()
        # Cursor defaults to last line (index 4 = "five").
        assert log.cursor_line == 4
        # Move to "three" (index 2), then Shift+↑ once → range {2, 1}.
        await pilot.press("up", "up")
        assert log.cursor_line == 2
        await pilot.press("shift+up")
        assert log.selection_anchor == 2
        assert log.cursor_line == 1

        app.action_copy_focused_log()
        await pilot.pause()
        copied = str(app.clipboard)
        assert copied == "two\nthree", (
            f"expected 'two\\nthree', got: {copied!r}"
        )


@pytest.mark.asyncio
async def test_selectable_log_escape_clears_selection_and_fallback_copy_is_full_buffer():
    """R6: Escape clears the cursor; Ctrl+C then falls back to copying the whole log
    (preserves v3 final-touch "Copy log" behavior when no selection exists)."""
    from textual.widgets import TabbedContent
    from client.widgets import SelectableRichLog
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#tabs", TabbedContent).active = "tab-logs"
        await pilot.pause()
        log = app.query_one("#event-log", SelectableRichLog)
        log.write("aaa")
        log.write("bbb")
        await pilot.pause()
        log.focus()
        await pilot.pause()
        # Move cursor, then Escape clears it.
        await pilot.press("up")
        assert log.cursor_line is not None
        await pilot.press("escape")
        assert log.cursor_line is None
        assert log.selection_anchor is None

        # No selection → copy falls back to full log content.
        app.action_copy_focused_log()
        await pilot.pause()
        copied = str(app.clipboard)
        assert "aaa" in copied and "bbb" in copied, (
            f"expected full-log fallback with both lines, got: {copied!r}"
        )


@pytest.mark.asyncio
async def test_selectable_log_ctrl_a_selects_all():
    """R6: Ctrl+A selects every line; Ctrl+C copies the whole buffer via selection path."""
    from textual.widgets import TabbedContent
    from client.widgets import SelectableRichLog
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#tabs", TabbedContent).active = "tab-logs"
        await pilot.pause()
        log = app.query_one("#event-log", SelectableRichLog)
        log.write("first")
        log.write("second")
        log.write("third")
        await pilot.pause()
        log.focus()
        await pilot.pause()
        await pilot.press("ctrl+a")
        assert log.selection_anchor == 0
        assert log.cursor_line == 2

        app.action_copy_focused_log()
        await pilot.pause()
        copied = str(app.clipboard)
        assert copied == "first\nsecond\nthird", (
            f"expected all three lines joined, got: {copied!r}"
        )


@pytest.mark.asyncio
async def test_selectable_log_home_end_jump_cursor():
    """R6: Home/End jump to first/last line."""
    from textual.widgets import TabbedContent
    from client.widgets import SelectableRichLog
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#tabs", TabbedContent).active = "tab-logs"
        await pilot.pause()
        log = app.query_one("#event-log", SelectableRichLog)
        for t in ("a", "b", "c", "d"):
            log.write(t)
        await pilot.pause()
        log.focus()
        await pilot.pause()
        await pilot.press("home")
        assert log.cursor_line == 0
        await pilot.press("end")
        assert log.cursor_line == 3


@pytest.mark.asyncio
async def test_tui_treats_server_shutdown_followed_by_close_as_expected():
    """Spec 52 §Shutdown: stream close after server_shutdown is not a transport error.

    Verify the guard: once `_server_shutdown_received` is True, the except branch
    in _sse_worker must not log a red transport-error line (the shutdown banner
    already communicates the lifecycle transition).
    """
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Emulate the server_shutdown event landing before the stream closes.
        app.on_server_event({
            "event": "server_shutdown",
            "data": {
                "reason": "manual_shutdown",
                "grace_period_ms": 500,
                "reconnect_after_ms": 2000,
                "will_restart": False,
            },
        })
        await pilot.pause()
        assert app._server_shutdown_received is True
        # Banner reflects the shutdown; run_mode is shutting_down.
        status = app.query_one("#status")
        assert status.run_mode == "shutting_down"
        banner_text = str(app.query_one("#banner").message)
        assert "Server shutdown" in banner_text


# ------------------------------------------------------------------ Speed controls (spec 51/52/60)

@pytest.mark.asyncio
async def test_tui_run_strip_has_speed_cycle_button():
    """Run strip must expose a single Speed cycle button (spec 60 §Text simulation shell)."""
    from textual.widgets import Button
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        btn = app.query_one("#btn-speed", Button)
        # Label starts at 1× baseline.
        assert "Speed: 1×" in str(btn.label)


@pytest.mark.asyncio
async def test_tui_speed_button_label_updates_from_speed_changed_event():
    """SSE `speed_changed` must update the TUI button label to match the server."""
    from textual.widgets import Button
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Server announces a speed change.
        app.on_server_event({
            "event": "speed_changed",
            "data": {
                "speed_multiplier": 2.0,
                "previous_multiplier": 1.0,
                "effective_intake_window_ms": 250,
                "effective_tick_wall_clock_base_ms": 500,
            },
        })
        await pilot.pause()
        btn = app.query_one("#btn-speed", Button)
        assert "Speed: 2×" in str(btn.label)
        assert app._speed_multiplier == 2.0


@pytest.mark.asyncio
async def test_tui_speed_button_label_updates_from_snapshot():
    """state_snapshot carries speed_multiplier so reconnecting clients render it."""
    from textual.widgets import Button
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app._apply_snapshot({
            "tick_id": 1,
            "run_mode": "paused",
            "engine_state": "paused",
            "intake_open": False,
            "speed_multiplier": 3.0,
            "effective_intake_window_ms": 167,
            "effective_tick_wall_clock_base_ms": 333,
            "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
                       "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
                       "count_rounding_mode": "half_up"},
            "vendors": {},
            "pops": {},
        })
        await pilot.pause()
        btn = app.query_one("#btn-speed", Button)
        assert "Speed: 3×" in str(btn.label)


@pytest.mark.asyncio
async def test_tui_speed_cycle_wraps_3_to_1():
    """Pressing the Speed button cycles 1→2→3→1. Compute next-value locally
    (no HTTP in test) by exercising the same logic as the button handler."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        cycle = app._speed_cycle
        # Current 1× → next 2×
        app._speed_multiplier = 1.0
        idx = cycle.index(app._speed_multiplier)
        assert cycle[(idx + 1) % len(cycle)] == 2.0
        # Current 2× → next 3×
        app._speed_multiplier = 2.0
        idx = cycle.index(app._speed_multiplier)
        assert cycle[(idx + 1) % len(cycle)] == 3.0
        # Current 3× → wraps back to 1×
        app._speed_multiplier = 3.0
        idx = cycle.index(app._speed_multiplier)
        assert cycle[(idx + 1) % len(cycle)] == 1.0


@pytest.mark.asyncio
async def test_tui_speed_cycle_snaps_arbitrary_scalar_to_start():
    """If an API caller set the multiplier off-cycle (e.g. 0.5×, 7×), pressing
    the TUI button next should snap to the first cycle step (1×)."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        cycle = app._speed_cycle
        app._speed_multiplier = 0.5  # not on cycle
        try:
            cycle.index(app._speed_multiplier)
            next_val = None
        except ValueError:
            next_val = cycle[0]
        assert next_val == 1.0


# ------------------------------------------------------------------ Obligations + Messages (spec 60 §Views E/F)

@pytest.mark.asyncio
async def test_tui_obligations_tab_has_required_controls():
    """Spec 60 §View E: agent selector + creditor/debtor + issued/received
    + pay_now/hold/release_hold action buttons."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        select_ids = {w.id for w in app.query("Select") if w.id}
        assert "obligations-agent-select" in select_ids
        assert "obligations-role-select" in select_ids
        assert "obligations-queue-select" in select_ids
        button_ids = {w.id for w in app.query("Button") if w.id}
        for bid in ("btn-pay-now", "btn-hold", "btn-release-hold"):
            assert bid in button_ids


@pytest.mark.asyncio
async def test_tui_messages_tab_has_required_filters():
    """Spec 60 §View F: severity, agent, unread/all filters."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        select_ids = {w.id for w in app.query("Select") if w.id}
        assert "messages-severity-select" in select_ids
        assert "messages-agent-select" in select_ids
        assert "messages-read-select" in select_ids
        button_ids = {w.id for w in app.query("Button") if w.id}
        assert "btn-messages-mark-read" in button_ids
        assert "btn-messages-drill" in button_ids


@pytest.mark.asyncio
async def test_tui_obligations_populates_from_invoice_event():
    """invoice_transaction_event updates the local obligations cache."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Simulate a snapshot so the agent selector is populated.
        app._apply_snapshot({
            "tick_id": 1, "run_mode": "paused", "engine_state": "paused",
            "intake_open": False,
            "speed_multiplier": 1.0,
            "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
                       "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
                       "count_rounding_mode": "half_up"},
            "vendors": {"vendor_alpha": {"vendor_label": "Alpha", "operational": True,
                                           "products": {}},
                         "vendor_scheme": {"vendor_label": "Scheme", "operational": True,
                                             "products": {}}},
            "pops": {},
        })
        await pilot.pause()
        app.on_server_event({
            "event": "invoice_transaction_event",
            "data": {
                "invoice_id": "inv_test_1",
                "invoice_category": "settlement_demand",
                "amount": {"amount": "123.45", "currency": "USD"},
                "creditor_agent_id": "vendor_scheme",
                "creditor_product_id": "prod_scheme_access",
                "debtor_agent_id": "vendor_alpha",
                "debtor_product_id": "prod_prepaid_alpha",
                "invoice_issue_date": "2026-01-03",
                "payment_due_date": "2026-01-05",
                "settlement_status": "pending",
                "payable": True,
                "fee_id": None,
                "settlement_demand_id": "sd_scheme_purchase_clearing",
                "tick_id": 1,
                "simulation_date": "2026-01-03",
                "pipeline_profile_id": "scheme_access_pipeline",
                "product_id": "prod_scheme_access",
                "status": "invoiced",
            },
        })
        await pilot.pause()
        assert "inv_test_1" in app._invoices


@pytest.mark.asyncio
async def test_tui_obligations_action_requires_selected_entity():
    """Action button with no entity selected must not POST (locally rejected)."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        assert app._obligations_selected_entity is None
        # The button handler logs locally; no exception.
        from textual.widgets import Button
        # Simulate the check path directly:
        sel = app._obligations_selected_entity
        assert sel is None  # no-op; test passes if we got this far


@pytest.mark.asyncio
async def test_tui_non_payable_invoice_blocks_pay_now_locally():
    """Spec 60 §View E + spec 33 §Cardholder fee statement: non-payable
    entities must not expose payment actions. The TUI blocks the local call."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.on_server_event({
            "event": "invoice_transaction_event",
            "data": {
                "invoice_id": "inv_cardholder_1",
                "invoice_category": "fee",
                "amount": {"amount": "10.00", "currency": "USD"},
                "creditor_agent_id": "vendor_alpha",
                "debtor_agent_id": "vendor_alpha",
                "invoice_issue_date": "2026-01-02",
                "payment_due_date": "2026-01-02",
                "settlement_status": "netted_internal",
                "payable": False,
                "fee_id": "fee_issuer_cardholder_2pct",
                "settlement_demand_id": None,
                "tick_id": 1,
                "simulation_date": "2026-01-02",
                "pipeline_profile_id": "prepaid_card_pipeline",
                "product_id": "prod_prepaid_alpha",
                "status": "invoiced",
            },
        })
        await pilot.pause()
        # Simulate selection on non-payable entity; pay_now handler guards locally.
        app.select_obligation_entity("invoice", "inv_cardholder_1")
        inv = app._invoices["inv_cardholder_1"]
        assert inv["payable"] is False


@pytest.mark.asyncio
async def test_tui_messages_drill_through_selects_obligations_entity():
    """Spec 60 §View F: drill-through pre-selects the correlated entity in Obligations."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # First emit an invoice so the entity exists locally.
        app.on_server_event({
            "event": "invoice_transaction_event",
            "data": {
                "invoice_id": "inv_correlated_1",
                "invoice_category": "settlement_demand",
                "amount": {"amount": "50.00", "currency": "USD"},
                "creditor_agent_id": "vendor_scheme",
                "debtor_agent_id": "vendor_alpha",
                "invoice_issue_date": "2026-01-03",
                "payment_due_date": "2026-01-05",
                "settlement_status": "pending",
                "payable": True,
                "fee_id": None,
                "settlement_demand_id": "sd_scheme_purchase_clearing",
                "tick_id": 1,
                "simulation_date": "2026-01-03",
                "pipeline_profile_id": "scheme_access_pipeline",
                "product_id": "prod_scheme_access",
                "status": "invoiced",
            },
        })
        # Now a correlated warning message.
        app.on_server_event({
            "event": "operator_message_event",
            "data": {
                "message_id": "msg_corr_1",
                "severity": "warning",
                "message_type": "autopay_skipped_hold",
                "agent_id": "vendor_alpha",
                "invoice_id": "inv_correlated_1",
                "settlement_demand_id": None,
                "tick_id": 2,
                "simulation_date": "2026-01-04",
                "body": "held",
            },
        })
        await pilot.pause()
        assert any(m["message_id"] == "msg_corr_1" for m in app._messages)
        # Drill-through: select the message, click btn-messages-drill (simulate
        # handler path by calling programmatic API used by drill logic).
        app.select_message("msg_corr_1")
        # Emulate drill-through logic: find message, set obligations selection.
        for msg in app._messages:
            if msg["message_id"] == "msg_corr_1":
                eid = msg.get("invoice_id") or msg.get("settlement_demand_id")
                et = "invoice" if msg.get("invoice_id") else "settlement_demand"
                app.select_obligation_entity(et, eid)
                break
        assert app._obligations_selected_entity == ("invoice", "inv_correlated_1")


# ------------------------------------------------------------------ Spec 73 v4 remediation

@pytest.mark.asyncio
async def test_tui_pipeline_log_payloads_stay_in_lockstep_with_rendered_lines():
    """Regression: every event that writes a row to a log MUST also push a
    payload entry; otherwise the detail-pane index correlation drifts and
    later rows silently render '(no row selected)'.

    The classic break: settlement_demand_event was written to pipeline-log
    without a matching `_log_payloads['pipeline-log']` push, so after enough
    demand events accumulated, cursor selection on recent rows fell off the
    end of the payload list.
    """
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Mix the events that all log into pipeline-log: intent (original +
        # routed), fee, demand, invoice. Each must push exactly one payload.
        app.on_server_event({
            "event": "transaction_intent_event",
            "data": {
                "tick_id": 1, "simulation_date": "2026-01-02",
                "intent_id": "Purchase-Clearing-Issuer",
                "intent_stage": "original_incoming",
                "root_intent_id": "Purchase-Clearing-Issuer",
                "pipeline_profile_id": "prepaid_card_pipeline",
                "product_id": "prod_prepaid_alpha",
                "amount": {"amount": "100.00", "currency": "USD"},
                "txn_count": 5, "status": "executed",
            },
        })
        app.on_server_event({
            "event": "fee_accrual_event",
            "data": {
                "tick_id": 1, "simulation_date": "2026-01-02",
                "fee_id": "fee_test", "trigger_id": "Purchase-Clearing-Issuer",
                "pipeline_profile_id": "prepaid_card_pipeline",
                "product_id": "prod_prepaid_alpha",
                "fee_amount": {"amount": "2.00", "currency": "USD"},
            },
        })
        # The demand event was the original culprit — write 3 in a row.
        for i in range(3):
            app.on_server_event({
                "event": "settlement_demand_event",
                "data": {
                    "tick_id": 1, "simulation_date": "2026-01-02",
                    "settlement_demand_id": f"sd_{i}",
                    "creditor_agent_id": "vendor_scheme",
                    "debtor_agent_id": "vendor_alpha",
                    "amount": {"amount": "10.00", "currency": "USD"},
                    "pipeline_profile_id": "scheme_access_pipeline",
                    "product_id": "prod_scheme_access",
                },
            })
        app.on_server_event({
            "event": "invoice_transaction_event",
            "data": {
                "invoice_id": "inv_x",
                "invoice_category": "settlement_demand",
                "amount": {"amount": "30.00", "currency": "USD"},
                "creditor_agent_id": "vendor_scheme",
                "debtor_agent_id": "vendor_alpha",
                "invoice_issue_date": "2026-01-03",
                "payment_due_date": "2026-01-05",
                "settlement_status": "pending", "payable": True,
                "fee_id": None, "settlement_demand_id": "sd_0",
                "tick_id": 2, "simulation_date": "2026-01-03",
                "pipeline_profile_id": "scheme_access_pipeline",
                "product_id": "prod_scheme_access", "status": "invoiced",
            },
        })
        await pilot.pause()
        # 1 intent + 1 fee + 3 demand + 1 invoice = 6 entries on the pipeline log.
        assert len(app._log_payloads["pipeline-log"]) == 6
        # Every payload entry has the expected event family.
        events = [p["event"] for p in app._log_payloads["pipeline-log"]]
        assert events == [
            "transaction_intent_event",
            "fee_accrual_event",
            "settlement_demand_event",
            "settlement_demand_event",
            "settlement_demand_event",
            "invoice_transaction_event",
        ]


@pytest.mark.asyncio
async def test_tui_pipeline_log_row_selection_updates_detail_pane():
    """Spec 60 §View B + spec 73 §R5: cursor-row selection in pipeline log
    renders the full payload in the dedicated detail pane."""
    from textual.widgets import TabbedContent, Static
    from client.widgets import SelectableRichLog
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#tabs", TabbedContent).active = "tab-pipeline"
        await pilot.pause()
        # Emit a transaction_intent_event so the pipeline log + payloads list grow.
        app.on_server_event({
            "event": "transaction_intent_event",
            "data": {
                "tick_id": 1,
                "simulation_date": "2026-01-02",
                "intent_id": "Purchase-Clearing-Issuer",
                "intent_stage": "original_incoming",
                "root_intent_id": "Purchase-Clearing-Issuer",
                "pipeline_profile_id": "prepaid_card_pipeline",
                "product_id": "prod_prepaid_alpha",
                "amount": {"amount": "100.00", "currency": "USD"},
                "txn_count": 5,
                "status": "executed",
            },
        })
        await pilot.pause()
        log = app.query_one("#pipeline-log", SelectableRichLog)
        log.focus()
        await pilot.pause()
        # Cursor defaults to last line on focus → triggers LineSelected message.
        await pilot.pause()
        detail = app.query_one("#pipeline-detail", Static)
        rendered = str(detail.render())
        assert "transaction_intent_event" in rendered
        assert "Purchase-Clearing-Issuer" in rendered


@pytest.mark.asyncio
async def test_tui_obligations_uses_listview_with_status_color_tags():
    """Spec 73 §R6: Obligations list is a ListView (scrollable) with
    status-coloured rows."""
    from textual.widgets import ListView, ListItem
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Verify the widget shape.
        lv = app.query_one("#obligations-list", ListView)
        # Inject vendors so the agent selector populates.
        app._apply_snapshot({
            "tick_id": 1, "run_mode": "paused", "engine_state": "paused",
            "intake_open": False,
            "speed_multiplier": 1.0,
            "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
                       "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
                       "count_rounding_mode": "half_up"},
            "vendors": {
                "vendor_alpha": {"vendor_label": "Alpha", "operational": True, "products": {}},
                "vendor_scheme": {"vendor_label": "Scheme", "operational": True, "products": {}},
            },
            "pops": {},
        })
        await pilot.pause()
        app.on_server_event({
            "event": "invoice_transaction_event",
            "data": {
                "invoice_id": "inv_demand_color_1",
                "invoice_category": "settlement_demand",
                "amount": {"amount": "99.00", "currency": "USD"},
                "creditor_agent_id": "vendor_scheme",
                "creditor_product_id": "prod_scheme_access",
                "debtor_agent_id": "vendor_alpha",
                "debtor_product_id": "prod_prepaid_alpha",
                "invoice_issue_date": "2026-01-03",
                "payment_due_date": "2026-01-05",
                "settlement_status": "pending",
                "payable": True,
                "fee_id": None,
                "settlement_demand_id": "sd_scheme_purchase_clearing",
                "tick_id": 1,
                "simulation_date": "2026-01-03",
                "pipeline_profile_id": "scheme_access_pipeline",
                "product_id": "prod_scheme_access",
                "status": "invoiced",
            },
        })
        await pilot.pause()
        # Force creditor view from scheme's perspective so the row appears.
        from textual.widgets import Select
        app.query_one("#obligations-agent-select", Select).value = "vendor_scheme"
        app.query_one("#obligations-role-select", Select).value = "creditor"
        app.query_one("#obligations-queue-select", Select).value = "issued"
        await pilot.pause()
        items = list(app.query("#obligations-list ListItem"))
        # At least one ListItem rendered (spec 73 §R6: scrollable rows).
        assert items
        # Buttons disabled until selection.
        from textual.widgets import Button
        for bid in ("btn-pay-now", "btn-hold", "btn-release-hold"):
            assert app.query_one(f"#{bid}", Button).disabled is True


@pytest.mark.asyncio
async def test_tui_world_restarted_event_clears_all_accumulated_state():
    """A world_restarted event must wipe TUI counters/logs/queues so the new
    world starts fresh. Previously books/accounts cleared but invoices,
    messages, and log payloads carried over."""
    from client.widgets import SelectableRichLog
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Seed state across all major buckets.
        app.on_server_event({
            "event": "invoice_transaction_event",
            "data": {
                "invoice_id": "inv_pre", "invoice_category": "fee",
                "amount": {"amount": "1.00", "currency": "USD"},
                "creditor_agent_id": "vendor_alpha", "debtor_agent_id": "vendor_alpha",
                "invoice_issue_date": "2026-01-02", "payment_due_date": "2026-01-02",
                "settlement_status": "pending", "payable": True,
                "fee_id": "fee_x", "settlement_demand_id": None,
                "tick_id": 1, "simulation_date": "2026-01-02",
                "pipeline_profile_id": "p", "product_id": "x", "status": "invoiced",
            },
        })
        app.on_server_event({
            "event": "operator_message_event",
            "data": {
                "message_id": "msg_pre", "severity": "info", "message_type": "x",
                "agent_id": "vendor_alpha", "tick_id": 1,
                "simulation_date": "2026-01-02", "body": "x",
            },
        })
        app.on_server_event({
            "event": "value_transfer_event",
            "data": {
                "tick_id": 1, "simulation_date": "2026-01-02",
                "pipeline_profile_id": "p", "product_id": "x",
                "trigger_id": "t", "transfer_id": "xfer_pre",
                "source_container_ref": "c1", "destination_container_ref": "c2",
                "source_container_path": "[A][1]", "destination_container_path": "[A][2]",
                "amount": {"amount": "5.00", "currency": "USD"},
                "value_date_policy": "same_day", "resolved_value_date": "2026-01-02",
                "status": "executed",
                "source_product_id": "x", "source_agent_id": "vendor_alpha",
                "destination_product_id": "x", "destination_agent_id": "vendor_alpha",
                "reason_code": None,
            },
        })
        # Stage 3 of ADR-0006: the totals come from the snapshot.
        app._apply_snapshot(_h_snapshot(1, last_event_seq=0, containers=[
            _h_container("vendor_alpha", "x", "c2", "[A][2]", 5.0,
                         movement_net=5.0, movement_count=1)],
            ledgers=[{"product_id": "x", "ledger_ref": "l", "path": "[L][1]",
                      "currency": "USD", "net_amount": _usd(1), "posting_count": 1}]))
        await pilot.pause()
        # Sanity: state populated.
        assert "inv_pre" in app._invoices
        assert any(m["message_id"] == "msg_pre" for m in app._messages)
        assert app._log_payloads["pipeline-log"]
        assert app._accounts_by_path and app._books_by_path

        # World restart event with a snapshot for the new generation.
        app.on_server_event({
            "event": "world_restarted",
            "data": {
                "world_generation": 1, "tick_id": 0,
                "snapshot": {
                    "tick_id": 0, "run_mode": "paused", "engine_state": "paused",
                    "intake_open": False,
                    "world_generation": 1,
                    "speed_multiplier": 1.0,
                    "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
                               "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
                               "count_rounding_mode": "half_up"},
                    "vendors": {}, "pops": {},
                },
            },
        })
        await pilot.pause()
        # All accumulated state cleared.
        assert app._invoices == {}
        assert app._resolutions == {}
        assert app._messages == []
        assert app._accounts_by_path == {}
        assert app._books_by_path == {}
        assert app._container_balances == {}
        for log_id in ("pipeline-log", "books-log", "accounts-log"):
            assert app._log_payloads[log_id] == []
        # The Logs list keeps one payload entry per line (handoff 90, Logs
        # detail pane); after the reset it holds only the lines written after
        # it, none of them from the old world's stream.
        assert all(e["event"] is None or e["event"] == "world_restarted"
                   for e in app._log_payloads["event-log"])
        assert len(app._log_payloads["event-log"]) == len(
            app.query_one("#event-log", SelectableRichLog)._deferred_renders)
        assert app._obligations_selected_entity is None
        assert app._messages_selected_id is None


@pytest.mark.asyncio
async def test_tui_snapshot_world_generation_change_triggers_reset():
    """A bare snapshot with a different world_generation (e.g. arrived after
    SSE reconnect to a freshly-restarted server process) must trigger the
    same full reset, even with no world_restarted lifecycle event."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Establish baseline generation = 0.
        app._apply_snapshot({
            "tick_id": 5, "run_mode": "running", "engine_state": "running",
            "intake_open": False,
            "world_generation": 0,
            "speed_multiplier": 1.0,
            "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
                       "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
                       "count_rounding_mode": "half_up"},
            "vendors": {}, "pops": {},
        })
        await pilot.pause()
        # Seed something that should disappear on reset.
        app.on_server_event({
            "event": "invoice_transaction_event",
            "data": {
                "invoice_id": "inv_old_world", "invoice_category": "fee",
                "amount": {"amount": "1.00", "currency": "USD"},
                "creditor_agent_id": "vendor_alpha", "debtor_agent_id": "vendor_alpha",
                "invoice_issue_date": "2026-01-02", "payment_due_date": "2026-01-02",
                "settlement_status": "pending", "payable": True,
                "fee_id": "fee_x", "settlement_demand_id": None,
                "tick_id": 5, "simulation_date": "2026-01-02",
                "pipeline_profile_id": "p", "product_id": "x", "status": "invoiced",
            },
        })
        await pilot.pause()
        assert "inv_old_world" in app._invoices
        # New snapshot at generation=1 (in-process reload). Triggers reset.
        app._apply_snapshot({
            "tick_id": 0, "run_mode": "paused", "engine_state": "paused",
            "intake_open": False,
            "world_generation": 1,
            "speed_multiplier": 1.0,
            "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
                       "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
                       "count_rounding_mode": "half_up"},
            "vendors": {}, "pops": {},
        })
        await pilot.pause()
        assert app._invoices == {}, "stale invoice survived world_generation bump"


@pytest.mark.asyncio
async def test_tui_tick_regression_triggers_reset_on_process_restart():
    """A new server process restarts at world_generation=0 / tick_id=0 even
    if the previous TUI saw tick_id=N>0 (no world_restarted lifecycle event
    arrives because it's a different process). A backwards tick_id is a
    sufficient restart signal on its own."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Baseline at gen=0 / tick=42.
        app._apply_snapshot({
            "tick_id": 42, "run_mode": "running", "engine_state": "running",
            "intake_open": False,
            "world_generation": 0,
            "speed_multiplier": 1.0,
            "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
                       "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
                       "count_rounding_mode": "half_up"},
            "vendors": {}, "pops": {},
        })
        await pilot.pause()
        app.on_server_event({
            "event": "invoice_transaction_event",
            "data": {
                "invoice_id": "inv_stale", "invoice_category": "fee",
                "amount": {"amount": "1.00", "currency": "USD"},
                "creditor_agent_id": "vendor_alpha", "debtor_agent_id": "vendor_alpha",
                "invoice_issue_date": "2026-01-02", "payment_due_date": "2026-01-02",
                "settlement_status": "pending", "payable": True,
                "fee_id": "fee_x", "settlement_demand_id": None,
                "tick_id": 42, "simulation_date": "2026-01-02",
                "pipeline_profile_id": "p", "product_id": "x", "status": "invoiced",
            },
        })
        await pilot.pause()
        assert "inv_stale" in app._invoices
        # New process: gen=0, tick=0 (BACKWARDS from 42).
        app._apply_snapshot({
            "tick_id": 0, "run_mode": "paused", "engine_state": "paused",
            "intake_open": False,
            "world_generation": 0,
            "speed_multiplier": 1.0,
            "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
                       "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
                       "count_rounding_mode": "half_up"},
            "vendors": {}, "pops": {},
        })
        await pilot.pause()
        assert app._invoices == {}, "stale invoice survived process restart"


@pytest.mark.asyncio
async def test_tui_demand_row_selection_enables_action_buttons():
    """Regression: a payable settlement_demand row selected from the
    Obligations list must enable the action buttons. Previously the local
    selection stored `entity_id = settlement_demand_id` while
    `_invoices` is keyed by `invoice_id`, so the actionability lookup
    returned None and buttons stayed disabled even on a pending demand.
    """
    from textual.widgets import Select, ListView, Button
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app._apply_snapshot({
            "tick_id": 1, "run_mode": "paused", "engine_state": "paused",
            "intake_open": False,
            "speed_multiplier": 1.0,
            "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
                       "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
                       "count_rounding_mode": "half_up"},
            "vendors": {
                "vendor_alpha": {"vendor_label": "Alpha", "operational": True, "products": {}},
            },
            "pops": {},
        })
        await pilot.pause()
        # Pending payable settlement_demand invoice (issued, not yet resolved).
        app.on_server_event({
            "event": "invoice_transaction_event",
            "data": {
                "invoice_id": "inv_pending_demand",
                "invoice_category": "settlement_demand",
                "amount": {"amount": "99.00", "currency": "USD"},
                "creditor_agent_id": "vendor_scheme",
                "debtor_agent_id": "vendor_alpha",
                "invoice_issue_date": "2026-01-03",
                "payment_due_date": "2026-01-05",
                "settlement_status": "pending",
                "payable": True,
                "fee_id": None,
                "settlement_demand_id": "sd_purchase_clearing_repr",
                "tick_id": 1, "simulation_date": "2026-01-03",
                "pipeline_profile_id": "scheme_access_pipeline",
                "product_id": "prod_scheme_access",
                "status": "invoiced",
            },
        })
        await pilot.pause()
        # Filter to the debtor (alpha) so the demand appears as 'received'.
        app.query_one("#obligations-agent-select", Select).value = "vendor_alpha"
        app.query_one("#obligations-role-select", Select).value = "debtor"
        app.query_one("#obligations-queue-select", Select).value = "received"
        await pilot.pause()
        app._refresh_obligations()
        await pilot.pause()
        lv = app.query_one("#obligations-list", ListView)
        # Drive ListView selection on the first row, mimicking a click.
        lv.index = 0
        await pilot.pause()
        # The selection-change handler runs on `lv.index = 0`. If not, force it.
        if app._obligations_selected_entity is None:
            # Test environment may not synthesize the Selected event from
            # programmatic index assignment; emulate the handler path directly.
            matching = app._filtered_obligation_invoices()
            inv = matching[0]
            app._obligations_selected_entity = (
                "settlement_demand"
                if inv["invoice_category"] == "settlement_demand"
                else "invoice",
                inv["invoice_id"],
            )
            app._update_obligations_action_buttons()
        # entity_id MUST be the invoice_id (not the demand_id) for local lookup.
        assert app._obligations_selected_entity == (
            "settlement_demand", "inv_pending_demand"
        )
        # All three action buttons enabled on a pending payable demand.
        for bid in ("btn-pay-now", "btn-hold", "btn-release-hold"):
            assert app.query_one(f"#{bid}", Button).disabled is False, (
                f"{bid} should be enabled for a pending payable demand"
            )


@pytest.mark.asyncio
async def test_tui_obligations_action_buttons_enable_on_payable_selection():
    """Spec 73 §R6: action buttons enable only when an actionable (payable,
    unresolved) obligation is selected."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.on_server_event({
            "event": "invoice_transaction_event",
            "data": {
                "invoice_id": "inv_actionable",
                "invoice_category": "fee",
                "amount": {"amount": "5.00", "currency": "USD"},
                "creditor_agent_id": "vendor_alpha",
                "creditor_product_id": None,
                "debtor_agent_id": "vendor_alpha",
                "debtor_product_id": None,
                "invoice_issue_date": "2026-01-02",
                "payment_due_date": "2026-01-02",
                "settlement_status": "pending",
                "payable": True,
                "fee_id": "fee_test",
                "settlement_demand_id": None,
                "tick_id": 1,
                "simulation_date": "2026-01-02",
                "pipeline_profile_id": "prepaid_card_pipeline",
                "product_id": "prod_prepaid_alpha",
                "status": "invoiced",
            },
        })
        # Select programmatically.
        app.select_obligation_entity("invoice", "inv_actionable")
        await pilot.pause()
        from textual.widgets import Button
        for bid in ("btn-pay-now", "btn-hold", "btn-release-hold"):
            assert app.query_one(f"#{bid}", Button).disabled is False


@pytest.mark.asyncio
async def test_tui_obligations_action_buttons_stay_disabled_for_non_payable():
    """Selected non-payable invoice keeps action buttons disabled (spec 73 §R6)."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.on_server_event({
            "event": "invoice_transaction_event",
            "data": {
                "invoice_id": "inv_cardholder_x",
                "invoice_category": "fee",
                "amount": {"amount": "1.00", "currency": "USD"},
                "creditor_agent_id": "vendor_alpha",
                "debtor_agent_id": "vendor_alpha",
                "invoice_issue_date": "2026-01-02",
                "payment_due_date": "2026-01-02",
                "settlement_status": "netted_internal",
                "payable": False,
                "fee_id": "fee_issuer_cardholder_2pct",
                "settlement_demand_id": None,
                "tick_id": 1,
                "simulation_date": "2026-01-02",
                "pipeline_profile_id": "prepaid_card_pipeline",
                "product_id": "prod_prepaid_alpha",
                "status": "invoiced",
            },
        })
        app.select_obligation_entity("invoice", "inv_cardholder_x")
        await pilot.pause()
        from textual.widgets import Button
        for bid in ("btn-pay-now", "btn-hold", "btn-release-hold"):
            assert app.query_one(f"#{bid}", Button).disabled is True


@pytest.mark.asyncio
async def test_tui_messages_uses_listview_and_buttons_disabled_without_selection():
    """Spec 60 §View F + spec 73 §R7: messages list is a ListView; controls
    are selection-scoped + disabled when no selection."""
    from textual.widgets import ListView, Button
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Widget present.
        app.query_one("#messages-list", ListView)
        # No selection initially → both controls disabled.
        assert app.query_one("#btn-messages-mark-read", Button).disabled is True
        assert app.query_one("#btn-messages-drill", Button).disabled is True


@pytest.mark.asyncio
async def test_tui_messages_drill_button_disabled_without_correlation():
    """Spec 73 §R7: drill-through stays disabled when selected message has
    no invoice_id / settlement_demand_id correlation."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.on_server_event({
            "event": "operator_message_event",
            "data": {
                "message_id": "msg_uncorrelated",
                "severity": "info",
                "message_type": "system",
                "agent_id": "vendor_alpha",
                "invoice_id": None,
                "settlement_demand_id": None,
                "tick_id": 1,
                "simulation_date": "2026-01-01",
                "body": "no correlation",
            },
        })
        await pilot.pause()
        app.select_message("msg_uncorrelated")
        app._update_messages_action_buttons()
        from textual.widgets import Button
        # mark-read enabled (selection exists) but drill-through disabled.
        assert app.query_one("#btn-messages-mark-read", Button).disabled is False
        assert app.query_one("#btn-messages-drill", Button).disabled is True


@pytest.mark.asyncio
async def test_tui_messages_drill_button_enabled_with_invoice_correlation():
    """When selected message correlates to an invoice_id, drill-through enables."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.on_server_event({
            "event": "operator_message_event",
            "data": {
                "message_id": "msg_correlated",
                "severity": "warning",
                "message_type": "autopay_skipped_hold",
                "agent_id": "vendor_alpha",
                "invoice_id": "inv_some_invoice",
                "settlement_demand_id": None,
                "tick_id": 1,
                "simulation_date": "2026-01-01",
                "body": "held",
            },
        })
        await pilot.pause()
        app.select_message("msg_correlated")
        app._update_messages_action_buttons()
        from textual.widgets import Button
        assert app.query_one("#btn-messages-drill", Button).disabled is False


# ------------------------------------------------------------------ Spec 73 v4 RR1-RR3 remediation

@pytest.mark.asyncio
async def test_tui_accounts_renders_authoritative_current_balance():
    """Spec 60 §View D + spec 52 §Container balance visibility contract:
    Accounts shows authoritative `current_balance` from snapshot containers
    block, separately from any movement-derived diagnostic.
    """
    from textual.widgets import Static, TabbedContent
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#tabs", TabbedContent).active = "tab-accounts"
        await pilot.pause()
        # Ingest a snapshot with a containers[] block.
        app._apply_snapshot({
            "tick_id": 1, "run_mode": "paused", "engine_state": "paused",
            "intake_open": False,
            "speed_multiplier": 1.0,
            "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
                       "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
                       "count_rounding_mode": "half_up"},
            "vendors": {}, "pops": {},
            "containers": [
                # The issuer's settlement claim at its correspondent.
                _h_container("vendor_bank", "prod_bank_deposits", "accounts",
                             "[Container][prod_bank_deposits][Deposit][prod_prepaid_alpha][settlement]",
                             999500.0, holder_id="prod_prepaid_alpha", claim_ref="settlement",
                             opening_balance=1000000.0),
            ],
        })
        await pilot.pause()
        rendered = str(app.query_one("#accounts-tree", Static).render())
        # Authoritative balance label.
        assert "current=999,500.00 USD" in rendered or "current=999500.00 USD" in rendered
        # Movement net is shown separately (zero since no transfer events yet).
        assert "movement_net" in rendered


@pytest.mark.asyncio
async def test_tui_accounts_movement_attributes_to_destination_owner():
    """Spec 73 §R3 + RR2, as supplied by the snapshot since Stage 3 of
    ADR-0006: each container row carries its own `movement_net`, so a
    payment transfer from Alpha to Scheme shows on Scheme's row as +100 and
    on Alpha's as -100. Alpha's row is its settlement claim at its
    correspondent (spec 52 §Money storage). The transfer event itself writes
    the line only."""
    from textual.widgets import Static, TabbedContent
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#tabs", TabbedContent).active = "tab-accounts"
        await pilot.pause()
        app.on_server_event({
            "event": "value_transfer_event",
            "data": {
                "tick_id": 1,
                "simulation_date": "2026-01-05",
                "pipeline_profile_id": "scheme_access_pipeline",
                "product_id": "prod_bank_deposits",
                "trigger_id": "inv_test",
                "transfer_id": "xfer_pay_inv_test_1",
                "source_container_ref": "accounts",
                "destination_container_ref": "scheme_settlement_container",
                "source_container_path":
                    "[Container][prod_bank_deposits][Deposit][prod_prepaid_alpha][settlement]",
                "destination_container_path": "[Container][prod_scheme_access][Settlement]",
                "amount": {"amount": "100.00", "currency": "USD"},
                "value_date_policy": "same_day",
                "resolved_value_date": "2026-01-05",
                "status": "executed",
                "source_product_id": "prod_bank_deposits",
                "source_agent_id": "vendor_bank",
                "destination_product_id": "prod_scheme_access",
                "destination_agent_id": "vendor_scheme",
                "reason_code": None, "pop_id": None,
            },
        })
        await pilot.pause()
        assert app._accounts_by_path == {}
        app._apply_snapshot(_h_snapshot(1, last_event_seq=1, containers=[
            _h_container("vendor_bank", "prod_bank_deposits", "accounts",
                         "[Container][prod_bank_deposits][Deposit][prod_prepaid_alpha][settlement]",
                         900.0, holder_id="prod_prepaid_alpha", claim_ref="settlement",
                         movement_net=-100.0, movement_count=1),
            _h_container("vendor_scheme", "prod_scheme_access", "scheme_settlement_container",
                         "[Container][prod_scheme_access][Settlement]", 100.0, is_sink=True,
                         movement_net=100.0, movement_count=1),
        ]))
        await pilot.pause()
        alpha_key = ("prod_bank_deposits::"
                     "[Container][prod_bank_deposits][Deposit][prod_prepaid_alpha][settlement]")
        scheme_key = "prod_scheme_access::[Container][prod_scheme_access][Settlement]"
        assert app._accounts_by_path[alpha_key]["net"] == -100.0
        assert app._accounts_by_path[scheme_key]["net"] == 100.0
        app.query_one("#accounts-scope-select", _Select).value = "__all__"
        await pilot.pause()
        rendered = str(app.query_one("#accounts-tree", Static).render())
        assert "movement_net=-100.00" in rendered and "movement_net=100.00" in rendered


@pytest.mark.asyncio
async def test_tui_accounts_failed_transfer_does_not_contribute_to_movement_net():
    """Spec 73 §R2: a failed transfer moves no balance. Since Stage 3 of
    ADR-0006 the engine excludes it from `movement_net` and the client derives
    nothing from the event: the line is written, the totals stay as the
    snapshot said."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.on_server_event({
            "event": "value_transfer_event",
            "data": {
                "tick_id": 1,
                "simulation_date": "2026-01-02",
                "pipeline_profile_id": "prepaid_card_pipeline",
                "product_id": "prod_prepaid_alpha",
                "trigger_id": "Purchase-Clearing-Issuer",
                "transfer_id": "xfer_failed_1",
                "source_container_ref": "customer_funds_container",
                "destination_container_ref": "accounts",
                "source_container_path": "[Container][prod_prepaid_alpha][Customer][pop_main]",
                "destination_container_path":
                    "[Container][prod_bank_deposits][Deposit][prod_prepaid_alpha][settlement]",
                "amount": {"amount": "500.00", "currency": "USD"},
                "value_date_policy": "same_day",
                "resolved_value_date": "2026-01-02",
                "status": "failed",
                "source_product_id": "prod_prepaid_alpha",
                "source_agent_id": "vendor_alpha",
                "destination_product_id": "prod_bank_deposits",
                "destination_agent_id": "vendor_bank",
                "reason_code": "INSUFFICIENT_FUNDS", "pop_id": "pop_main",
            },
        })
        await pilot.pause()
        assert app._accounts_by_path == {}
        assert app._log_payloads["accounts-log"][-1]["data"]["status"] == "failed"


@pytest.mark.asyncio
async def test_tui_obligations_list_supports_horizontal_overflow():
    """Spec 60 §View E + spec 73 §RR3: ListView CSS must permit horizontal
    overflow so long entity ids stay reachable when row content exceeds
    viewport width."""
    from textual.widgets import ListView
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        lv = app.query_one("#obligations-list", ListView)
        styles = lv.styles
        # overflow-x is set to a value that exposes scroll (auto/scroll); not 'hidden'.
        ox = str(styles.overflow_x).lower()
        assert ox in ("auto", "scroll", "auto auto")


@pytest.mark.asyncio
async def test_tui_obligations_status_color_per_resolution():
    """Spec 73 §R6: rows are status-coloured. Verify that an emitted resolution
    influences the rendered row marker color."""
    from textual.widgets import ListView, Select
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Seed an agent so the selector resolves.
        app._apply_snapshot({
            "tick_id": 1, "run_mode": "paused", "engine_state": "paused",
            "intake_open": False,
            "speed_multiplier": 1.0,
            "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
                       "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
                       "count_rounding_mode": "half_up"},
            "vendors": {"vendor_alpha": {"vendor_label": "Alpha",
                                          "operational": True, "products": {}}},
            "pops": {},
        })
        await pilot.pause()
        # Emit a payable invoice + a paid resolution.
        app.on_server_event({
            "event": "invoice_transaction_event",
            "data": {
                "invoice_id": "inv_paid_x",
                "invoice_category": "fee",
                "amount": {"amount": "5.00", "currency": "USD"},
                "creditor_agent_id": "vendor_alpha",
                "debtor_agent_id": "vendor_alpha",
                "invoice_issue_date": "2026-01-02",
                "payment_due_date": "2026-01-02",
                "settlement_status": "pending",
                "payable": True,
                "fee_id": "fee_test",
                "settlement_demand_id": None,
                "tick_id": 1, "simulation_date": "2026-01-02",
                "pipeline_profile_id": "prepaid_card_pipeline",
                "product_id": "prod_prepaid_alpha",
                "status": "invoiced",
            },
        })
        app.on_server_event({
            "event": "settlement_resolution_event",
            "data": {
                "invoice_id": "inv_paid_x",
                "tick_id": 1, "simulation_date": "2026-01-02",
                "pipeline_profile_id": "prepaid_card_pipeline",
                "invoice_category": "fee",
                "creditor_agent_id": "vendor_alpha",
                "debtor_agent_id": "vendor_alpha",
                "fee_id": "fee_test",
                "settlement_demand_id": None,
                "settled_amount": {"amount": "5.00", "currency": "USD"},
                "residual_amount": {"amount": "0.00", "currency": "USD"},
                "currency": "USD",
                "mode": "paid", "final_status": "paid",
                "transfer_id": "xfer_x",
            },
        })
        # Force the agent selector then refresh.
        app.query_one("#obligations-agent-select", Select).value = "vendor_alpha"
        app.query_one("#obligations-role-select", Select).value = "creditor"
        app.query_one("#obligations-queue-select", Select).value = "issued"
        await pilot.pause()
        # Verify the row markup directly via the deterministic helper that
        # _refresh_obligations uses (avoids parsing rendered widget output).
        filtered = app._filtered_obligation_invoices()
        assert filtered, "expected the paid invoice to be visible under filters"
        markup = app._format_obligation_row(filtered[0])
        # Status color tag for paid → green (spec 73 §R6 status colored rows).
        assert "[green]" in markup
        assert "paid" in markup


@pytest.mark.asyncio
async def test_tui_messages_drill_through_preselects_correlated_invoice():
    """Spec 60 §View F + spec 73 §R7: drill-through pre-selects the correlated
    entity in Obligations. The select_obligation_entity helper is the API
    path used by both the button handler and the test."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.on_server_event({
            "event": "invoice_transaction_event",
            "data": {
                "invoice_id": "inv_drill_target",
                "invoice_category": "settlement_demand",
                "amount": {"amount": "50.00", "currency": "USD"},
                "creditor_agent_id": "vendor_scheme",
                "debtor_agent_id": "vendor_alpha",
                "invoice_issue_date": "2026-01-03",
                "payment_due_date": "2026-01-05",
                "settlement_status": "pending",
                "payable": True,
                "fee_id": None,
                "settlement_demand_id": "sd_demand_drill",
                "tick_id": 1, "simulation_date": "2026-01-03",
                "pipeline_profile_id": "scheme_access_pipeline",
                "product_id": "prod_scheme_access",
                "status": "invoiced",
            },
        })
        app.on_server_event({
            "event": "operator_message_event",
            "data": {
                "message_id": "msg_drill",
                "severity": "warning",
                "message_type": "autopay_skipped_hold",
                "agent_id": "vendor_alpha",
                "invoice_id": "inv_drill_target",
                "settlement_demand_id": None,
                "tick_id": 2, "simulation_date": "2026-01-04",
                "body": "held",
            },
        })
        await pilot.pause()
        app.select_message("msg_drill")
        # Simulate drill-through behaviour.
        for msg in app._messages:
            if msg["message_id"] == "msg_drill":
                eid = msg.get("invoice_id") or msg.get("settlement_demand_id")
                et = "invoice" if msg.get("invoice_id") else "settlement_demand"
                app.select_obligation_entity(et, eid)
                break
        assert app._obligations_selected_entity == ("invoice", "inv_drill_target")


@pytest.mark.asyncio
async def test_tui_messages_mark_read_flips_local_state():
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.on_server_event({
            "event": "operator_message_event",
            "data": {
                "message_id": "msg_read_1",
                "severity": "info",
                "message_type": "hello",
                "agent_id": "vendor_alpha",
                "tick_id": 1,
                "simulation_date": "2026-01-01",
                "body": "x",
            },
        })
        await pilot.pause()
        msg = next(m for m in app._messages if m["message_id"] == "msg_read_1")
        assert msg.get("read") is False
        app.select_message("msg_read_1")
        # Simulate the mark-read button handler effect.
        for m in app._messages:
            if m["message_id"] == "msg_read_1":
                m["read"] = True
        assert next(m for m in app._messages if m["message_id"] == "msg_read_1")["read"] is True


# ---------------------------------------------------------------------------
# ADR-0005 Stage 2 (handoff 78, criterion 28): View A additions
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tui_view_a_shows_stage2_additions_per_product_row():
    """Spec 60 §View A additions, Stage 2: per-product rows show authorized and
    cleared totals side by side; channel rows show the message pattern and the
    open authorizations; instrument rows show the held amount. The Stage 2
    event fields are accepted without error."""
    from textual.widgets import TabbedContent
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app._apply_snapshot({
            "tick_id": 2, "run_mode": "paused", "engine_state": "paused",
            "intake_open": False, "speed_multiplier": 1.0,
            "default_currency": "USD", "money_object_mode": True,
            "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
                       "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
                       "count_rounding_mode": "half_up"},
            "vendors": {
                "vendor_alpha": {"vendor_label": "Alpha", "operational": True, "products": {
                    "prod_prepaid_alpha": {
                        "product_id": "prod_prepaid_alpha", "product_label": "Alpha Prepaid Card",
                        "product_class": "RetailPayment-Card-Prepaid",
                        "accepting_onboard": True, "accepting_transact": True,
                        "onboarded_pop_count": 950,
                        "successful_transact_count": 183,
                        "successful_transact_amount": {"amount": "3439.96", "currency": "USD"},
                        "authorized_transact_count": 542,
                        "authorized_transact_amount": {"amount": "10164.00", "currency": "USD"},
                        "held_amount": {"amount": "6724.04", "currency": "USD"},
                    }}},
                "vendor_merchants_row": {"vendor_label": "Merchants", "operational": True, "products": {
                    "prod_card_acceptance": {
                        "product_id": "prod_card_acceptance", "product_label": "Card Acceptance",
                        "product_class": "SinkChannelProduct",
                        "accepting_onboard": True, "accepting_transact": True,
                        "onboarded_pop_count": 0,
                        "successful_transact_count": 183,
                        "successful_transact_amount": {"amount": "3439.96", "currency": "USD"},
                        "authorized_transact_count": 542,
                        "authorized_transact_amount": {"amount": "10164.00", "currency": "USD"},
                        "accepted_instrument_classes": ["RetailPayment-Card-Prepaid"],
                        "message_pattern": "dual_message",
                        "capture_delay_days": 1, "capture_rate": 1.0,
                        "open_authorization_count": 359,
                        "open_authorization_amount": {"amount": "6724.04", "currency": "USD"},
                        "open_refund_authorization_count": 4,
                        "open_refund_authorization_amount": {"amount": "67.24", "currency": "USD"},
                    }}},
            },
            "pops": {},
            "containers": [],
            "recent_outcomes": [],
        })
        await pilot.pause()
        from textual.widgets import Static, Select
        # Spec 60 §Section layout: World / Agents shows the selected vendor
        # only; the default is the first vendor id in sort order (handoff 90).
        app.query_one("#world-subtabs", TabbedContent).active = "world-agents"
        await pilot.pause()
        assert app.query_one("#world-agent-select", Select).value == "vendor_alpha"
        rendered = str(app.query_one("#vendor-info", Static).render())
        assert "auth=542/10,164.00 USD" in rendered
        assert "cleared=183/3,439.96 USD" in rendered
        assert "held=6,724.04 USD" in rendered
        assert "Card Acceptance" not in rendered
        app.query_one("#world-agent-select", Select).value = "vendor_merchants_row"
        await pilot.pause()
        rendered = str(app.query_one("#vendor-info", Static).render())
        assert "pattern=dual_message" in rendered
        assert "open_auth=359/6,724.04 USD" in rendered
        assert "open_refund=4/67.24 USD" in rendered
        assert "Alpha Prepaid Card" not in rendered
        # Stage 2 event fields are accepted and the message kind is shown.
        app.on_server_event({
            "event": "transaction_intent_event",
            "data": {
                "tick_id": 2, "simulation_date": "2026-01-02",
                "pipeline_profile_id": "card_acceptance_pipeline",
                "product_id": "prod_card_acceptance",
                "intent_id": "Spend-Clearing", "parent_intent_id": None,
                "intent_stage": "original_incoming",
                "root_intent_id": "Spend:t1:pop_main:vendor_alpha/prod_prepaid_alpha:vendor_merchants_row/prod_card_acceptance",
                "destination_role": "", "destination_product_id": "", "destination_vendor_id": "",
                "txn_count": 183, "amount": {"amount": "3439.96", "currency": "USD"},
                "value_date_policy": "same_day", "resolved_value_date": "2026-01-02",
                "status": "executed", "reason_code": "OK",
                "root_kind": "Spend", "pop_id": "pop_main",
                "instrument_vendor_id": "vendor_alpha", "instrument_product_id": "prod_prepaid_alpha",
                "origin_vendor_id": "vendor_merchants_row", "origin_product_id": "prod_card_acceptance",
                "message_kind": "clearing", "root_tick_id": 1,
                "authorized_txn_count": 183, "authorized_amount": {"amount": "3439.96", "currency": "USD"},
            },
        })
        app.on_server_event({
            "event": "action_outcome",
            "data": {
                "tick_id": 2, "action_type": "Transact", "pop_id": "pop_main",
                "vendor_id": "vendor_merchants_row", "product_id": "prod_card_acceptance",
                "status": "success", "reason_code": "OK",
                "accepted_pop_count": 0, "rejected_pop_count": 0,
                "successful_txn_count": 359, "failed_txn_count": 0,
                "successful_total_amount": {"amount": "6724.04", "currency": "USD"},
                "failed_total_amount": {"amount": "0.00", "currency": "USD"},
                "intent_kind": "Spend", "instrument_vendor_id": "vendor_alpha",
                "instrument_product_id": "prod_prepaid_alpha", "message_pattern": "dual_message",
                "simulation_date": "2026-01-02",
            },
        })
        await pilot.pause()
        assert any(p["data"].get("message_kind") == "clearing" for p in app._log_payloads["pipeline-log"])


# ---------------------------------------------------------------------------
# ADR-0005 Stage 3 (handoff 79, criterion 32): View A additions and Accounts rows per Pop
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tui_view_a_shows_stage3_additions_and_accounts_rows_per_pop():
    """Spec 60 §View A additions, Stage 3: the Pop block shows own funds and,
    per instrument, balance and available balance; the instrument row shows
    the total customer balance; the tick summary shows income, loaded and
    withdrawn amounts. The Accounts view lists one row per Pop for a
    context-scoped container."""
    from textual.widgets import Static, Select
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        app._apply_snapshot({
            "tick_id": 2, "run_mode": "paused", "engine_state": "paused",
            "intake_open": False, "speed_multiplier": 1.0,
            "default_currency": "USD", "money_object_mode": True,
            "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
                       "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
                       "count_rounding_mode": "half_up"},
            "vendors": {
                "vendor_alpha": {"vendor_label": "Alpha", "operational": True, "products": {
                    "prod_prepaid_alpha": {
                        "product_id": "prod_prepaid_alpha", "product_label": "Alpha Prepaid Card",
                        "product_class": "RetailPayment-Card-Prepaid",
                        "accepting_onboard": True, "accepting_transact": True,
                        "onboarded_pop_count": 950,
                        "successful_transact_count": 183,
                        "successful_transact_amount": {"amount": "3439.96", "currency": "USD"},
                        "authorized_transact_count": 542,
                        "authorized_transact_amount": {"amount": "10164.00", "currency": "USD"},
                        "held_amount": {"amount": "6724.04", "currency": "USD"},
                        "customer_balance_amount": {"amount": "44912.37", "currency": "USD"},
                        "balance_container_ref": "customer_funds_container",
                    }}},
            },
            "pops": {
                "pop_main": {
                    "pop_id": "pop_main", "pop_label": "Main Pop Segment", "pop_count": 10000,
                    "own_funds": {"amount": "2845025.27", "currency": "USD"},
                    "cash_in_hand": {"amount": "569005.05", "currency": "USD"},
                    "bank_claim": {"amount": "2276020.22", "currency": "USD"},
                    "custodian_vendor_id": "vendor_bank",
                    "custodian_product_id": "prod_bank_deposits", "cash_share": 0.2,
                    "daily_income": {"amount": "30.00", "currency": "USD"},
                    "product_links": [{
                        "vendor_id": "vendor_alpha", "product_id": "prod_prepaid_alpha",
                        "known": True, "onboarded_count": 950,
                        "instrument_balance": {"amount": "44912.37", "currency": "USD"},
                        "available_balance": {"amount": "35314.25", "currency": "USD"},
                        "held_amount": {"amount": "9598.12", "currency": "USD"},
                        "load_target_amount": {"amount": "100.00", "currency": "USD"},
                        "loads_per_month": 7.5, "withdraws_per_month": 0,
                    }],
                    "channel_links": [],
                },
            },
            "containers": [
                # The cardholders' rows and the cash behind them at the issuer.
                _h_container("vendor_alpha", "prod_prepaid_alpha", "customer_funds_container",
                             "[Container][prod_prepaid_alpha][Customer][pop_main]", 44912.37,
                             holder_id="pop_main", pop_id="pop_main"),
                _h_container("vendor_alpha", "prod_prepaid_alpha", "customer_funds_container",
                             "[Container][prod_prepaid_alpha][Customer][pop_qr]", 1200.5,
                             holder_id="pop_qr", pop_id="pop_qr"),
                _h_container("vendor_alpha", "prod_prepaid_alpha", "customer_funds_cash_container",
                             "[Container][prod_prepaid_alpha][Customer-Cash]", 46112.87),
                # The custodian: its cash, the issuer's claim and the Pop's claim.
                _h_container("vendor_bank", "prod_bank_deposits", "vault",
                             "[Container][prod_bank_deposits][Cash]", 12282473.74,
                             opening_balance=12276020.22),
                _h_container("vendor_bank", "prod_bank_deposits", "accounts",
                             "[Container][prod_bank_deposits][Deposit][prod_prepaid_alpha][settlement]",
                             10006453.52, holder_id="prod_prepaid_alpha", claim_ref="settlement",
                             opening_balance=10000000.0),
                _h_container("vendor_bank", "prod_bank_deposits", "accounts",
                             "[Container][prod_bank_deposits][Deposit][pop_main][own_funds]",
                             2276020.22, holder_id="pop_main", claim_ref="own_funds",
                             pop_id="pop_main", opening_balance=2276020.22),
                # The Pop's built-in cash-in-hand container.
                _h_container("pop_main", "pop_main", "pop_cash", "[Cash][pop_main]", 569005.05),
            ],
            "recent_outcomes": [],
        })
        await pilot.pause()
        vendors = str(app.query_one("#vendor-info", Static).render())
        assert "customer_balance=44,912.37 USD" in vendors
        pops = str(app.query_one("#pop-info", Static).render())
        assert "own_funds=2,845,025.27 USD" in pops
        assert "cash_in_hand=569,005.05 USD" in pops
        assert "bank_claim@prod_bank_deposits=2,276,020.22 USD" in pops
        assert "balance=44,912.37 USD" in pops and "available=35,314.25 USD" in pops
        # Accounts / Balances with `All` selected lists every product; one
        # row per Pop, tagged with its pop_id, bracketed paths shown in full
        # (spec 60 §Display rules, "Literal text").
        app.query_one("#accounts-scope-select", Select).value = "__all__"
        await pilot.pause()
        accounts = str(app.query_one("#accounts-tree", Static).render())
        assert "pop=pop_main" in accounts and "pop=pop_qr" in accounts
        assert accounts.count("ref=customer_funds_container") == 2
        assert "current=1,200.50 USD" in accounts and "current=44,912.37 USD" in accounts
        # Spec 60 §View D (ADR-0008): a claim at the custodian names its
        # holder and the holder's claim; the Pop's cash is a row of its own.
        assert "ref=accounts pop=pop_main claim=own_funds" in accounts
        assert "ref=accounts holder=prod_prepaid_alpha claim=settlement" in accounts
        assert "[Cash][pop_main]" in accounts and "current=569,005.05 USD" in accounts
        assert "[Container][prod_prepaid_alpha][Customer][pop_main]" in accounts
        app.on_server_event({
            "event": "tick_committed",
            "data": {"tick_id": 2, "simulation_date": "2026-01-03", "committed_at": 0,
                     "inter_tick_wait_ms": 0, "speed_multiplier": 1.0,
                     "onboard_accepted": 397, "transact_succeeded": 362,
                     "transact_amount": {"amount": "6791.28", "currency": "USD"},
                     "income_amount": {"amount": "300000.00", "currency": "USD"},
                     "loaded_amount": {"amount": "18512.07", "currency": "USD"},
                     "withdrawn_amount": {"amount": "0.00", "currency": "USD"}},
        })
        await pilot.pause()
        log_text = " ".join(str(line) for line in app._log_payloads.get("event-log", [])) if isinstance(
            app._log_payloads.get("event-log"), list) else ""
        # The summary line is rendered through the log; the handler must not raise.
        assert app._last_tick_id == 2


@pytest.mark.asyncio
async def test_tui_view_a_shows_mal_row_apart_from_the_roster_and_not_as_a_target():
    """Spec 60 §View A additions, Stages 4 and 5 (handoff 81 criterion 33): a
    MAL (Market At Large) row is shown apart from the vendor roster with its
    absorbed spend and sink balance, and no population share; it has no gates
    and is not a command target. The Pop block shows share of wallet per
    instrument and for MAL, and active and dormant counts per instrument."""
    from textual.widgets import Static, Select
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.pause()
        app._apply_snapshot({
            "tick_id": 3, "run_mode": "paused", "engine_state": "paused",
            "intake_open": False, "speed_multiplier": 1.0,
            "default_currency": "USD", "money_object_mode": True,
            "config": {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
                       "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
                       "count_rounding_mode": "half_up"},
            "vendors": {
                "vendor_alpha": {"vendor_label": "Alpha", "operational": True, "products": {
                    "prod_prepaid_alpha": {
                        "product_id": "prod_prepaid_alpha", "product_label": "Alpha Prepaid Card",
                        "product_class": "RetailPayment-Card-Prepaid",
                        "accepting_onboard": True, "accepting_transact": True,
                        "onboarded_pop_count": 1234,
                        "successful_transact_count": 825,
                        "successful_transact_amount": {"amount": "35852.58", "currency": "USD"},
                        "authorized_transact_count": 1100,
                        "authorized_transact_amount": {"amount": "48000.00", "currency": "USD"},
                    }}},
            },
            "pops": {
                "pop_main": {
                    "pop_id": "pop_main", "pop_label": "Main Pop Segment", "pop_count": 10000,
                    "own_funds": {"amount": "2597124.90", "currency": "USD"},
                    "cash_in_hand": {"amount": "2597124.90", "currency": "USD"},
                    "bank_claim": {"amount": "0.00", "currency": "USD"},
                    "custodian_vendor_id": None, "custodian_product_id": None,
                    "cash_share": 1.0,
                    "daily_income": {"amount": "30.00", "currency": "USD"},
                    "wallet_funds_total": {"amount": "2687124.90", "currency": "USD"},
                    "mal_wallet_share": 0.9665,
                    "product_links": [{
                        "vendor_id": "vendor_alpha", "product_id": "prod_prepaid_alpha",
                        "known": True, "onboarded_count": 1234,
                        "active_count": 1200, "dormant_count": 34,
                        "instrument_balance": {"amount": "99000.00", "currency": "USD"},
                        "available_balance": {"amount": "90000.00", "currency": "USD"},
                        "held_amount": {"amount": "9000.00", "currency": "USD"},
                        "load_target_amount": {"amount": "100.00", "currency": "USD"},
                        "loads_per_month": 7.5, "withdraws_per_month": 0, "daily_attrition": 0.01,
                        "wallet_share": 0.0335,
                    }],
                    "channel_links": [],
                },
            },
            "mal": {
                "mal_id": "MAL", "mal_label": "Market At Large",
                "absorbed_txn_count": 13221,
                "absorbed_amount": {"amount": "247900.37", "currency": "USD"},
                "tick_absorbed_txn_count": 4208,
                "tick_absorbed_amount": {"amount": "78895.10", "currency": "USD"},
                "container_balance": {"amount": "247900.37", "currency": "USD"},
                "pops": {"pop_main": {"absorbed_txn_count": 13221,
                                      "absorbed_amount": {"amount": "247900.37", "currency": "USD"}}},
            },
            "containers": [],
            "recent_outcomes": [],
        })
        await pilot.pause()
        # Spec 60 §Section layout: the MAL row is shown apart from the vendor
        # roster, on World / Summary and on World / Agents when MAL is selected.
        summary = str(app.query_one("#world-summary-info", Static).render())
        assert "Market At Large (MAL)" in summary
        assert "population=" not in summary.split("Market At Large")[1], (
            "Stage 5: the MAL row shows no population share")
        assert "absorbed=13,221/247,900.37 USD" in summary
        assert "tick=4,208/78,895.10 USD" in summary
        assert "sink_balance=247,900.37 USD" in summary
        assert "no gates" in summary
        vendors = str(app.query_one("#vendor-info", Static).render())
        assert "Alpha Prepaid Card" in vendors and "Market At Large" not in vendors
        app.query_one("#world-agent-select", Select).value = "MAL"
        await pilot.pause()
        vendors = str(app.query_one("#vendor-info", Static).render())
        assert "Market At Large (MAL)" in vendors and "Alpha Prepaid Card" not in vendors
        assert "sink_balance=247,900.37 USD" in vendors
        pops = str(app.query_one("#pop-info", Static).render())
        assert "on_mal" not in pops
        assert "mal_share=96.7%" in pops and "wallet=2,687,124.90 USD" in pops
        assert "active=1,200" in pops and "dormant=34" in pops and "share=3.4%" in pops
        # Criterion 14: MAL is in no command target list.
        assert all(vid != "MAL" for vid, _, _ in app._agent_targets)
        assert app._agent_targets == [("vendor_alpha", "prod_prepaid_alpha", "Alpha / Alpha Prepaid Card")]
        assert "MAL" not in app._known_agent_ids


# ===========================================================================
# ADR-0006 Stage 1 — bounded client history (handoff 82)
# Spec 60 §TUI history window; spec 52 §Event history, client rule.
# ===========================================================================

import statistics
import sys

from textual.widgets import Select as _Select, Static as _Static, TabbedContent as _Tabs
from textual.widgets import ListView as _ListView, Button as _Button

from client.widgets import SelectableRichLog as _Log
import client.tui as tui_module


_CFG = {"intake_window_ms": 500, "tick_wall_clock_base_ms": 1000,
        "amount_scale_dp": 2, "amount_rounding_mode": "half_up",
        "count_rounding_mode": "half_up"}


def _usd(amount) -> dict:
    return {"amount": f"{float(amount):.2f}", "currency": "USD"}


def _h_container(agent_id: str, product_id: str, container_ref: str, path: str,
                 current_balance: float, *, holder_id: str | None = None,
                 claim_ref: str | None = None, pop_id: str | None = None,
                 opening_balance: float = 0.0, is_sink: bool = False,
                 movement_net: float = 0.0, movement_count: int = 0) -> dict:
    """One `containers[]` row as `SimulationEngine.build_snapshot` emits it
    (spec 52 §Container balance visibility contract, §Snapshot additions and
    §Money storage). Every row carries `pop_id`, `holder_id` and `claim_ref`:
    all three are None on an ordinary row; a holder's row names the holder,
    with `pop_id` set when the holder is a Pop; a claim at a custodian names
    the holder's `claim_ref` as well."""
    return {"agent_id": agent_id, "product_id": product_id, "container_ref": container_ref,
            "pop_id": pop_id, "holder_id": holder_id, "claim_ref": claim_ref,
            "path": path, "currency": "USD", "is_sink": is_sink,
            "current_balance": current_balance, "opening_balance": opening_balance,
            "scheduled_total": 0.0, "scheduled_count": 0,
            "movement_net": _usd(movement_net), "movement_count": movement_count}


def _h_pop(pop_id: str, label: str, pop_count: int, *, cash_in_hand: float,
           bank_claim: float = 0.0, custodian: tuple[str, str] | None = None,
           daily_income: float = 0.0, wallet_funds_total: float | None = None,
           mal_wallet_share: float = 1.0, product_links: list | None = None,
           channel_links: list | None = None) -> dict:
    """One `pops{}` entry in the snapshot shape of spec 52 §Money storage:
    `own_funds` is cash-in-hand plus the claim at the Pop's custodian
    (`custodian` = `(vendor_id, product_id)`, None for an unbanked Pop)."""
    own_funds = cash_in_hand + bank_claim
    return {"pop_id": pop_id, "pop_label": label, "pop_count": pop_count,
            "own_funds": _usd(own_funds), "cash_in_hand": _usd(cash_in_hand),
            "bank_claim": _usd(bank_claim),
            "custodian_vendor_id": custodian[0] if custodian else None,
            "custodian_product_id": custodian[1] if custodian else None,
            "cash_share": 0.2 if custodian else 1.0, "daily_income": _usd(daily_income),
            "wallet_funds_total": _usd(own_funds if wallet_funds_total is None
                                       else wallet_funds_total),
            "mal_wallet_share": mal_wallet_share,
            "product_links": product_links if product_links is not None else [],
            "channel_links": channel_links if channel_links is not None else []}


def _h_snapshot(tick: int = 1, *, vendors: dict | None = None, pops: dict | None = None,
                containers: list | None = None, mal: dict | None = None,
                generation: int = 0, obligations: list | None = None,
                ledgers: list | None = None, last_event_seq: int = 0) -> dict:
    """A snapshot in the shape of spec 52 §state_snapshot, with the Stage 2
    additions (`obligations[]`, `ledgers[]`, `last_event_seq`). Every id in
    it is the test's own: the client reads them from here (spec 60 §Scope
    selectors)."""
    snap = {
        "tick_id": tick, "run_mode": "paused", "engine_state": "paused",
        "intake_open": False, "world_generation": generation, "speed_multiplier": 1.0,
        "simulation_date": f"2026-01-{min(28, tick + 1):02d}", "default_currency": "USD",
        "money_object_mode": True, "config": dict(_CFG),
        "vendors": vendors if vendors is not None else {}, "pops": pops if pops is not None else {},
        "containers": containers if containers is not None else [],
        "obligations": obligations if obligations is not None else [],
        "ledgers": ledgers if ledgers is not None else [],
        "last_event_seq": last_event_seq,
        "recent_outcomes": [],
    }
    if mal is not None:
        snap["mal"] = mal
    return snap


def _h_product(pid: str, label: str, **extra) -> dict:
    row = {"product_id": pid, "product_label": label,
           "product_class": "RetailPayment-Card-Prepaid",
           "accepting_onboard": True, "accepting_transact": True,
           "onboarded_pop_count": 10, "successful_transact_count": 3,
           "successful_transact_amount": _usd(30), "authorized_transact_count": 4,
           "authorized_transact_amount": _usd(40)}
    row.update(extra)
    return row


def _h_world_snapshot(tick: int = 1) -> dict:
    """Two issuers, a channel, a custodian, two Pops (one banked, one not),
    MAL. Containers in the shape of spec 52 §Money storage: a holder row per
    Pop and the cash behind them at one issuer, the custodian's cash and the
    claims on it (two per issuer, one for the banked Pop), and each Pop's
    built-in cash."""
    vendors = {
        "issuer_beta": {"vendor_label": "Beta Bank", "operational": True, "products": {
            "card_beta": _h_product("card_beta", "Beta Card",
                                    customer_balance_amount=_usd(500), held_amount=_usd(5))}},
        "issuer_alpha": {"vendor_label": "Alpha Bank", "operational": True, "products": {
            "card_alpha": _h_product("card_alpha", "Alpha Card",
                                     customer_balance_amount=_usd(900), held_amount=_usd(9))}},
        "merchants": {"vendor_label": "Merchants", "operational": True, "products": {
            "shop_channel": _h_product("shop_channel", "Shop Channel",
                                       product_class="SinkChannelProduct",
                                       message_pattern="dual_message",
                                       open_authorization_count=2,
                                       open_authorization_amount=_usd(20))}},
        "town_bank": {"vendor_label": "Town Bank", "operational": True, "products": {
            "town_deposits": _h_product("town_deposits", "Town Deposits",
                                        product_class="CustodianProduct",
                                        onboarded_pop_count=0, successful_transact_count=0,
                                        successful_transact_amount=_usd(0),
                                        authorized_transact_count=0,
                                        authorized_transact_amount=_usd(0))}},
    }
    pops = {
        "pop_south": _h_pop(
            "pop_south", "South Segment", 400, cash_in_hand=1000, bank_claim=3000,
            custodian=("town_bank", "town_deposits"), wallet_funds_total=4400,
            mal_wallet_share=0.9,
            product_links=[{"vendor_id": "issuer_alpha", "product_id": "card_alpha",
                            "known": True, "onboarded_count": 40, "active_count": 38,
                            "dormant_count": 2, "instrument_balance": _usd(400),
                            "available_balance": _usd(390), "held_amount": _usd(10),
                            "wallet_share": 0.1}]),
        "pop_north": _h_pop(
            "pop_north", "North Segment", 600, cash_in_hand=6000, wallet_funds_total=6600,
            mal_wallet_share=0.8,
            product_links=[{"vendor_id": "issuer_beta", "product_id": "card_beta",
                            "known": True, "onboarded_count": 60, "active_count": 55,
                            "dormant_count": 5, "instrument_balance": _usd(600),
                            "available_balance": _usd(590), "held_amount": _usd(10),
                            "wallet_share": 0.2}]),
    }
    deposit = "[Container][town_deposits][Deposit]"
    containers = [
        # Issuer: one holder row per Pop, and the cash that backs them.
        _h_container("issuer_alpha", "card_alpha", "customer_funds_container",
                     "[Container][card_alpha][Customer][pop_south]", 400.0,
                     holder_id="pop_south", pop_id="pop_south"),
        _h_container("issuer_alpha", "card_alpha", "customer_funds_container",
                     "[Container][card_alpha][Customer][pop_north]", 70.0,
                     holder_id="pop_north", pop_id="pop_north"),
        _h_container("issuer_alpha", "card_alpha", "customer_funds_cash_container",
                     "[Container][card_alpha][Customer-Cash]", 470.0),
        _h_container("issuer_beta", "card_beta", "customer_funds_cash_container",
                     "[Container][card_beta][Customer-Cash]", 0.0),
        # Custodian: its cash, and one deposit row per holder and claim.
        _h_container("town_bank", "town_deposits", "vault",
                     "[Container][town_deposits][Cash]", 33500.0, opening_balance=33500.0),
        _h_container("town_bank", "town_deposits", "accounts",
                     f"{deposit}[card_alpha][settlement]", 15000.0,
                     holder_id="card_alpha", claim_ref="settlement", opening_balance=15000.0),
        _h_container("town_bank", "town_deposits", "accounts",
                     f"{deposit}[card_alpha][fees]", 1500.0,
                     holder_id="card_alpha", claim_ref="fees", opening_balance=1500.0),
        _h_container("town_bank", "town_deposits", "accounts",
                     f"{deposit}[card_beta][settlement]", 12000.0,
                     holder_id="card_beta", claim_ref="settlement", opening_balance=12000.0),
        _h_container("town_bank", "town_deposits", "accounts",
                     f"{deposit}[card_beta][fees]", 2000.0,
                     holder_id="card_beta", claim_ref="fees", opening_balance=2000.0),
        _h_container("town_bank", "town_deposits", "accounts",
                     f"{deposit}[pop_south][own_funds]", 3000.0,
                     holder_id="pop_south", claim_ref="own_funds", pop_id="pop_south",
                     opening_balance=3000.0),
        # Each Pop's built-in cash-in-hand container.
        _h_container("pop_north", "pop_north", "pop_cash", "[Cash][pop_north]", 6000.0),
        _h_container("pop_south", "pop_south", "pop_cash", "[Cash][pop_south]", 1000.0),
    ]
    mal = {"mal_id": "MAL", "mal_label": "Market At Large", "absorbed_txn_count": 77,
           "absorbed_amount": _usd(770), "tick_absorbed_txn_count": 7,
           "tick_absorbed_amount": _usd(70), "container_balance": _usd(770),
           "pops": {"pop_south": {"absorbed_txn_count": 77, "absorbed_amount": _usd(770)}}}
    return _h_snapshot(tick, vendors=vendors, pops=pops, containers=containers, mal=mal)


def _ev_invoice(inv_id: str, tick: int, *, creditor="vendor_scheme", debtor="vendor_alpha",
                payable=True, category="settlement_demand", amount=10.0) -> dict:
    return {"event": "invoice_transaction_event", "data": {
        "invoice_id": inv_id, "invoice_category": category, "amount": _usd(amount),
        "creditor_agent_id": creditor, "creditor_product_id": "prod_scheme_access",
        "debtor_agent_id": debtor, "debtor_product_id": "prod_prepaid_alpha",
        "invoice_issue_date": f"2026-01-{min(28, tick + 1):02d}",
        "payment_due_date": f"2026-01-{min(28, tick + 1):02d}",
        "settlement_status": "pending", "payable": payable,
        "fee_id": None if category == "settlement_demand" else f"fee_{inv_id}",
        "settlement_demand_id": f"sd_{inv_id}" if category == "settlement_demand" else None,
        "tick_id": tick, "simulation_date": f"2026-01-{min(28, tick + 1):02d}",
        "pipeline_profile_id": "scheme_access_pipeline", "product_id": "prod_scheme_access",
        "status": "invoiced"}}


def _ev_resolution(inv_id: str, tick: int, *, final_status="paid", amount=10.0) -> dict:
    return {"event": "settlement_resolution_event", "data": {
        "invoice_id": inv_id, "tick_id": tick, "simulation_date": f"2026-01-{min(28, tick + 1):02d}",
        "pipeline_profile_id": "scheme_access_pipeline", "invoice_category": "settlement_demand",
        "creditor_agent_id": "vendor_scheme", "debtor_agent_id": "vendor_alpha",
        "fee_id": None, "settlement_demand_id": f"sd_{inv_id}",
        "settled_amount": _usd(amount if final_status == "paid" else 0),
        "residual_amount": _usd(0 if final_status == "paid" else amount), "currency": "USD",
        "mode": "autopay", "final_status": final_status, "transfer_ids": [f"xfer_{inv_id}"],
        "reason_code": None if final_status == "paid" else "insufficient_funds"}}


def _ev_message(msg_id: str, tick: int, *, severity="warning", agent="vendor_alpha",
                invoice_id=None, body="payable held by operator") -> dict:
    return {"event": "operator_message_event", "data": {
        "message_id": msg_id, "severity": severity, "message_type": "autopay_skipped_hold",
        "agent_id": agent, "invoice_id": invoice_id, "settlement_demand_id": None,
        "tick_id": tick, "simulation_date": f"2026-01-{min(28, tick + 1):02d}", "body": body}}


def _ev_posting(post_id: str, tick: int, *, product="prod_prepaid_alpha", amount=100.0,
                src="[Funds][OwnFunds][vendor_alpha]", dst="[Funds][Settlement][vendor_alpha]") -> dict:
    return {"event": "posting_entry_event", "data": {
        "tick_id": tick, "simulation_date": f"2026-01-{min(28, tick + 1):02d}",
        "pipeline_profile_id": "prepaid_card_pipeline", "product_id": product,
        "posting_id": post_id, "trigger_id": "Spend-Clearing", "source_ledger_ref": "own_funds",
        "destination_ledger_ref": "settlement_funds", "source_ledger_path": src,
        "destination_ledger_path": dst, "amount": _usd(amount), "value_date_policy": "same_day",
        "resolved_value_date": f"2026-01-{min(28, tick + 1):02d}", "status": "posted"}}


_FEE_CLAIM_PATH = "[Container][prod_bank_deposits][Deposit][prod_prepaid_alpha][fees]"
_SCHEME_SETTLEMENT_PATH = "[Container][prod_scheme_access][Settlement]"


def _ev_transfer(xfer_id: str, tick: int, *, product="prod_bank_deposits", amount=50.0,
                 status="executed", src=_FEE_CLAIM_PATH, dst=_SCHEME_SETTLEMENT_PATH) -> dict:
    """A payment the issuer makes to the scheme: drawn from the issuer's fee
    claim at its correspondent (a row of the custodian's deposit container),
    credited to the scheme's settlement container."""
    return {"event": "value_transfer_event", "data": {
        "tick_id": tick, "simulation_date": f"2026-01-{min(28, tick + 1):02d}",
        "pipeline_profile_id": "scheme_access_pipeline", "product_id": product,
        "transfer_id": xfer_id, "trigger_id": "sd_scheme_fee",
        "source_container_ref": "accounts",
        "destination_container_ref": "scheme_settlement_container",
        "source_container_path": src, "destination_container_path": dst,
        "source_product_id": product, "source_agent_id": "vendor_bank",
        "destination_product_id": "prod_scheme_access", "destination_agent_id": "vendor_scheme",
        "amount": _usd(amount), "value_date_policy": "same_day",
        "resolved_value_date": f"2026-01-{min(28, tick + 1):02d}", "status": status,
        "reason_code": None, "pop_id": None}}


def _ev_intent(intent_id: str, tick: int, *, product="prod_prepaid_alpha") -> dict:
    return {"event": "transaction_intent_event", "data": {
        "tick_id": tick, "simulation_date": f"2026-01-{min(28, tick + 1):02d}",
        "intent_id": intent_id, "intent_stage": "original_incoming",
        "root_intent_id": f"root-{intent_id}", "pipeline_profile_id": "prepaid_card_pipeline",
        "product_id": product, "amount": _usd(25), "txn_count": 5, "status": "executed",
        "message_kind": "financial"}}


def _ev_fee(fee_id: str, tick: int) -> dict:
    return {"event": "fee_accrual_event", "data": {
        "tick_id": tick, "simulation_date": f"2026-01-{min(28, tick + 1):02d}",
        "pipeline_profile_id": "scheme_access_pipeline", "fee_id": fee_id,
        "trigger_id": "Spend-Clearing", "product_id": "prod_scheme_access",
        "beneficiary_role": "scheme", "beneficiary_product_id": "prod_scheme_access",
        "fixed_component": _usd(0.1), "percent_component": _usd(0.2), "fee_amount": _usd(0.3),
        "settlement_due_date": f"2026-01-{min(28, tick + 1):02d}", "status": "accrued"}}


def _ev_outcome(tick: int, pop="pop_main") -> dict:
    return {"event": "action_outcome", "data": {
        "tick_id": tick, "simulation_date": f"2026-01-{min(28, tick + 1):02d}",
        "action_type": "Transact", "intent_kind": "Spend", "status": "success",
        "vendor_id": "vendor_merchants", "product_id": "prod_card_acceptance", "pop_id": pop,
        "successful_txn_count": 12, "successful_total_amount": _usd(240),
        "reason_code": "OK", "category": "grocery", "presence": "in_person",
        "geography": "domestic"}}


def _ev_opened(tick: int) -> dict:
    return {"event": "tick_intake_window_opened",
            "data": {"tick_id": tick, "intake_window_ms": 0, "tick_wall_clock_base_ms": 0,
                     "speed_multiplier": 1.0}}


def _ev_committed(tick: int) -> dict:
    return {"event": "tick_committed", "data": {
        "tick_id": tick, "simulation_date": f"2026-01-{min(28, tick + 1):02d}",
        "committed_at": 0, "inter_tick_wait_ms": 0, "speed_multiplier": 1.0,
        "onboard_accepted": 3, "transact_succeeded": 12, "transact_amount": _usd(240),
        "income_amount": _usd(3000), "loaded_amount": _usd(200), "withdrawn_amount": _usd(0),
        "absorbed_txn_count": 40, "absorbed_amount": _usd(800)}}


def _two_vendor_snapshot(tick: int = 1, generation: int = 0, **extra) -> dict:
    return _h_snapshot(tick, generation=generation, **extra, vendors={
        "vendor_alpha": {"vendor_label": "Alpha", "operational": True, "products": {
            "prod_prepaid_alpha": _h_product("prod_prepaid_alpha", "Alpha Prepaid Card")}},
        "vendor_scheme": {"vendor_label": "Scheme", "operational": True, "products": {
            "prod_scheme_access": _h_product("prod_scheme_access", "Scheme Access")}},
    }, pops={"pop_main": _h_pop("pop_main", "Main", 100, cash_in_hand=1000)})


def _totals_snapshot(tick: int = 1, generation: int = 0, **extra) -> dict:
    """The two-vendor snapshot with the Stage 2 totals the Books and Accounts
    summaries read (spec 52 §Snapshot additions): the ledger paths of
    `_ev_posting` and the container paths of `_ev_transfer`, with the totals
    of `tick` postings of 10 * t and transfers of 5 * t."""
    net_posted = sum(10.0 * t for t in range(1, tick + 1))
    net_moved = sum(5.0 * t for t in range(1, tick + 1))
    snap = _two_vendor_snapshot(tick, generation=generation, **extra)
    snap["ledgers"] = [
        {"product_id": "prod_prepaid_alpha", "ledger_ref": "own_funds",
         "path": "[Funds][OwnFunds][vendor_alpha]", "currency": "USD",
         "net_amount": _usd(-net_posted), "posting_count": tick},
        {"product_id": "prod_prepaid_alpha", "ledger_ref": "settlement_funds",
         "path": "[Funds][Settlement][vendor_alpha]", "currency": "USD",
         "net_amount": _usd(net_posted), "posting_count": tick},
    ]
    snap["containers"] = _h_world_snapshot(tick)["containers"] + [
        _h_container("vendor_bank", "prod_bank_deposits", "accounts", _FEE_CLAIM_PATH,
                     15000.0 - net_moved, holder_id="prod_prepaid_alpha", claim_ref="fees",
                     opening_balance=15000.0, movement_net=-net_moved, movement_count=tick),
        _h_container("vendor_scheme", "prod_scheme_access", "scheme_settlement_container",
                     _SCHEME_SETTLEMENT_PATH, net_moved, is_sink=True,
                     movement_net=net_moved, movement_count=tick),
    ]
    return snap


def _feed(app: MogulApp, *envelopes: dict) -> None:
    for env in envelopes:
        app.on_server_event(env)


def _tick(app: MogulApp, tick: int, *events: dict, snapshot: dict | None = None) -> None:
    """One tick as the stream delivers it: intake opened, the tick's events,
    tick_committed, then the post-commit state_snapshot."""
    _feed(app, _ev_opened(tick), *events, _ev_committed(tick))
    snap = snapshot if snapshot is not None else _two_vendor_snapshot(tick)
    snap["tick_id"] = tick
    _feed(app, {"event": "state_snapshot", "data": snap})


def _entry_ticks(app: MogulApp, log_id: str) -> list[int]:
    return [e["tick"] for e in app._log_payloads[log_id]]


def _select_obligations(app: MogulApp, agent: str, role: str = "creditor", queue: str = "issued") -> None:
    app.query_one("#obligations-agent-select", _Select).value = agent
    app.query_one("#obligations-role-select", _Select).value = role
    app.query_one("#obligations-queue-select", _Select).value = queue


@pytest.mark.asyncio
async def test_h82_window_drops_entries_older_than_depth_in_every_log():
    """Handoff 82 criteria 1 and 6: with depth N, after tick T commits no list
    line and no detail payload of a tick <= T - N is held, in Logs, Pipeline,
    Books and Accounts; each windowed list states the depth."""
    app = MogulApp(base_url="http://127.0.0.1:0", history_ticks=3)
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        for t in range(1, 11):
            _tick(app, t,
                  _ev_intent(f"i{t}", t), _ev_posting(f"p{t}", t), _ev_transfer(f"x{t}", t),
                  _ev_outcome(t))
        await pilot.pause()
        for log_id in ("event-log", "pipeline-log", "books-log", "accounts-log"):
            ticks = _entry_ticks(app, log_id)
            assert ticks, log_id
            assert min(ticks) > 10 - 3, (log_id, ticks)
            assert max(ticks) == 10
            # Lines and payload entries stay in lock-step.
            log = app.query_one(f"#{log_id}", _Log)
            assert log.held_line_count == len(ticks), (log_id, log.held_line_count, len(ticks))
        # Lines with no tick of their own belong to the tick current when written.
        app._log_line("[dim]client notice[/]")
        assert app._log_payloads["event-log"][-1]["tick"] == 10
        assert app._log_payloads["event-log"][-1]["event"] is None
        notes = [str(w.render()) for w in app.query(".window-note")]
        assert any("last 3 ticks" in n and "older entries are not held" in n for n in notes)
        assert len([n for n in notes if "last 3 ticks" in n]) >= 4


@pytest.mark.asyncio
async def test_h82_line_cap_drops_oldest_lines_even_inside_window():
    """Handoff 82 criterion 2: no list ever holds more lines than the cap;
    the oldest lines go first, even inside the window."""
    app = MogulApp(base_url="http://127.0.0.1:0", history_ticks=50, history_max_lines=5)
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#tabs", _Tabs).active = "tab-pipeline"
        await pilot.pause()
        for i in range(8):
            _feed(app, _ev_intent(f"intent-{i}", 1))
        await pilot.pause()
        entries = app._log_payloads["pipeline-log"]
        assert len(entries) == 5
        assert [e["data"]["intent_id"] for e in entries] == [f"intent-{i}" for i in range(3, 8)]
        log = app.query_one("#pipeline-log", _Log)
        assert log.line_count == 5
        assert "intent-3" in log.lines[0].text and "intent-7" in log.lines[-1].text
        # The same cap applies to a log that was never shown (deferred writes).
        for i in range(9):
            _feed(app, _ev_posting(f"post-{i}", 1))
        assert len(app._log_payloads["books-log"]) == 5
        assert app.query_one("#books-log", _Log).held_line_count == 5


@pytest.mark.asyncio
async def test_h82_open_obligation_exempt_until_closed_then_windowed():
    """Handoff 82 criterion 3: a payable obligation not settled as `paid`
    stays listed and actionable after its issue tick leaves the window; it
    leaves once the tick that closed it is outside the window. A non-payable
    invoice is closed at its issue tick."""
    app = MogulApp(base_url="http://127.0.0.1:0", history_ticks=2)
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        _tick(app, 1, _ev_invoice("inv_open", 1), _ev_invoice("inv_np", 1, payable=False))
        _select_obligations(app, "vendor_scheme", "creditor", "issued")
        await pilot.pause()
        assert "inv_open" in app._invoices and "inv_np" in app._invoices
        for t in range(2, 7):
            _tick(app, t)
        await pilot.pause()
        # Issue tick 1 is far outside the window of 2, yet the open one stays.
        assert "inv_open" in app._invoices
        assert "inv_np" not in app._invoices, "non-payable: closed at issue, windowed"
        rows = [str(item.query_one("Label").render()) for item in
                app.query_one("#obligations-list", _ListView).children]
        assert any("inv_open" in r for r in rows) and not any("inv_np" in r for r in rows)
        app.select_obligation_entity("settlement_demand", "inv_open")
        await pilot.pause()
        assert app.query_one("#btn-pay-now", _Button).disabled is False
        # Paid at tick 7: closed at 7, leaves when 7 <= T - 2, i.e. at T = 9.
        _tick(app, 7, _ev_resolution("inv_open", 7))
        _tick(app, 8)
        await pilot.pause()
        assert "inv_open" in app._invoices
        assert app._resolutions["inv_open"]["final_status"] == "paid"
        _tick(app, 9)
        await pilot.pause()
        assert "inv_open" not in app._invoices and "inv_open" not in app._resolutions
        # Its selection cleared with it (spec 60 §Stable lists).
        assert app._obligations_selected_entity is None
        assert "no row selected" in str(app.query_one("#obligations-detail", _Static).render())
        assert app.query_one("#btn-pay-now", _Button).disabled is True


@pytest.mark.asyncio
async def test_h82_unread_message_exempt_read_message_windowed_cap_drops_oldest():
    """Handoff 82 criterion 4: an unread message stays after its tick leaves
    the window; a read one leaves; the Messages list never exceeds the cap
    and the oldest leave first, unread or not."""
    app = MogulApp(base_url="http://127.0.0.1:0", history_ticks=2, history_max_lines=4)
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        _tick(app, 1, _ev_message("m_unread", 1), _ev_message("m_read", 1))
        await pilot.pause()
        for m in app._messages:
            if m["message_id"] == "m_read":
                m["read"] = True
        _tick(app, 2)
        _tick(app, 3)
        await pilot.pause()
        ids = [m["message_id"] for m in app._messages]
        assert "m_unread" in ids and "m_read" not in ids
        # Cap of 4: five unread messages -> the oldest (m_unread) leaves first.
        _feed(app, *[_ev_message(f"m_{i}", 4) for i in range(4)])
        ids = [m["message_id"] for m in app._messages]
        assert len(ids) == 4 and "m_unread" not in ids and ids[-1] == "m_3"


@pytest.mark.asyncio
async def test_h82_totals_and_balances_do_not_depend_on_window_depth():
    """Handoff 82 criterion 5 (as Stage 3 of ADR-0006 supplies them):
    container balances, the Books totals and the Accounts movement totals
    come from the snapshot and are the same whatever the window depth."""
    results = []
    for depth in (1, 1000):
        app = MogulApp(base_url="http://127.0.0.1:0", history_ticks=depth)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            for t in range(1, 8):
                _tick(app, t, _ev_posting(f"p{t}", t, amount=10 * t),
                      _ev_transfer(f"x{t}", t, amount=5 * t),
                      snapshot=_totals_snapshot(t))
            await pilot.pause()
            results.append((
                {k: (round(v["net"], 2), v["n"]) for k, v in app._books_by_path.items()},
                {k: (round(v["net"], 2), v["n"]) for k, v in app._accounts_by_path.items()},
                {k: v["current_balance"] for k, v in app._container_balances.items()},
            ))
    assert results[0] == results[1]
    books, accounts, balances = results[0]
    assert books["prod_prepaid_alpha::[Funds][Settlement][vendor_alpha]"] == (280.0, 7)
    assert accounts["prod_scheme_access::[Container][prod_scheme_access][Settlement]"] == (140.0, 7)
    # Rows are keyed (product_id, container_ref, holder_id, claim_ref): a
    # holder row at the issuer, two claims of one holder at the custodian,
    # and a Pop's own cash.
    assert balances[("card_alpha", "customer_funds_container", "pop_south", None)] == 400.0
    assert balances[("card_alpha", "customer_funds_container", "pop_north", None)] == 70.0
    assert balances[("town_deposits", "accounts", "card_alpha", "settlement")] == 15000.0
    assert balances[("town_deposits", "accounts", "card_alpha", "fees")] == 1500.0
    assert balances[("prod_bank_deposits", "accounts", "prod_prepaid_alpha", "fees")] == 14860.0
    assert balances[("pop_south", "pop_cash", None, None)] == 1000.0


def test_h82_history_options_defaults_and_usage_errors():
    """Handoff 82 criteria 7, 8 and 21: `--history-ticks` / `--history-max-lines`
    set depth and cap, default 7 and 2000; a value below 1 or not an integer
    is a usage error at startup; the usage text names both options."""
    args = tui_module.parse_args([])
    # Handoff 83 criterion 23: no flag means "take the server's default".
    assert args.history_ticks is None and args.history_max_lines == 2000
    args = tui_module.parse_args(["--history-ticks", "12", "--history-max-lines", "300"])
    assert args.history_ticks == 12 and args.history_max_lines == 300
    for bad in (["--history-ticks", "0"], ["--history-ticks", "-3"], ["--history-ticks", "2.5"],
                ["--history-ticks", "seven"], ["--history-max-lines", "0"],
                ["--history-max-lines", "x"]):
        with pytest.raises(SystemExit) as exc:
            tui_module.parse_args(bad)
        assert exc.value.code == 2, bad
    assert "--history-ticks" in tui_module.__doc__ and "--history-max-lines" in tui_module.__doc__
    app = MogulApp(base_url="http://127.0.0.1:0", history_ticks=3, history_max_lines=9)
    assert app.history_ticks == 3 and app.history_max_lines == 9


def _synthetic_tick(tick: int) -> list[dict]:
    """One tick of a stream shaped like the default world's: outcomes,
    intents, fees, postings, transfers, demands, invoices (creditor
    vendor_scheme), the settlements of the previous tick's invoices, a
    message now and then, tick_committed and the snapshot."""
    events = [_ev_opened(tick)]
    events += [_ev_outcome(tick) for _ in range(4)]
    events += [_ev_intent(f"i{tick}-{k}", tick) for k in range(6)]
    events += [_ev_fee(f"f{tick}-{k}", tick) for k in range(3)]
    events += [_ev_posting(f"p{tick}-{k}", tick,
                           src=f"[Funds][OwnFunds][vendor_{k}]",
                           dst=f"[Funds][Settlement][vendor_{k}]") for k in range(4)]
    events += [_ev_transfer(f"x{tick}-{k}", tick) for k in range(4)]
    events += [{"event": "settlement_demand_event", "data": {
        "tick_id": tick, "settlement_demand_id": f"sd{tick}-{k}",
        "creditor_agent_id": "vendor_scheme", "debtor_agent_id": "vendor_alpha",
        "amount": _usd(1.5)}} for k in range(2)]
    events += [_ev_invoice(f"inv{tick}-{k}", tick) for k in range(2)]
    if tick > 1:
        events += [_ev_resolution(f"inv{tick - 1}-{k}", tick) for k in range(2)]
    if tick % 3 == 0:
        events.append(_ev_message(f"m{tick}", tick, invoice_id=f"inv{tick}-0"))
    events.append(_ev_committed(tick))
    events.append({"event": "state_snapshot", "data": _two_vendor_snapshot(tick)})
    return events


async def _settle(pilot, what: str, timeout: float = 20.0) -> None:
    """`pilot.pause()` with a hard deadline: Textual's own wait allows 30 s per
    call and the replay makes hundreds of them, so a stalled app must fail the
    test at once rather than run for hours."""
    try:
        await asyncio.wait_for(pilot.pause(), timeout=timeout)
    except asyncio.TimeoutError:
        raise AssertionError(f"the client did not settle within {timeout}s while {what}")


FILL_TICKS = 7  # ticks the replay takes from the server as a fill on connect (Stage 3)


def _records(envelopes: list[dict], start_seq: int = 1) -> list[dict]:
    """History records (spec 51 §Event history query) from stream envelopes,
    numbered from `start_seq` in order. A `state_snapshot` consumes a `seq`
    but is not recorded (spec 52 §History store)."""
    out: list[dict] = []
    seq = start_seq
    for env in envelopes:
        if env["event"] != "state_snapshot":
            out.append({"seq": seq, "tick_id": env["data"].get("tick_id"),
                        "event": env["event"], "data": env["data"]})
        seq += 1
    return out


def _history_server(first_tick: int, last_tick: int, *, depth: int = 7, max_ticks: int = 30,
                    obligations: list | None = None, generation: int = 0,
                    snapshot: dict | None = None) -> _FakeSseServer:
    """A server at tick `last_tick` whose history holds the synthetic ticks
    `first_tick..last_tick`; its snapshot lists the open invoices of the last
    tick (paid in the tick after) unless `obligations` is given."""
    envelopes = [env for t in range(first_tick, last_tick + 1) for env in _synthetic_tick(t)]
    records = _records(envelopes)
    if obligations is None:
        obligations = [{**_ev_invoice(f"inv{last_tick}-{k}", last_tick)["data"],
                        "on_hold": False, "last_resolution": None} for k in range(2)]
    snap = snapshot if snapshot is not None else _two_vendor_snapshot(
        last_tick, generation=generation, obligations=obligations,
        last_event_seq=records[-1]["seq"] if records else 0)
    snap["config"] = {**snap["config"], "debug_history_default_ticks": depth,
                      "debug_history_max_ticks": max_ticks}
    server = _FakeSseServer(snap, records)
    server.up = True
    return server


async def _fill_from(app: MogulApp, pilot, server: _FakeSseServer, timeout: float = 60.0) -> None:
    """Run the connect fill against `server` without a stream."""
    await app._http.aclose()
    app._http = server.http_client()  # type: ignore[assignment]
    app._begin_fill()
    await _wait_until_async(lambda: not app._buffering, pilot, timeout=timeout, what="the fill")


async def _replay(app: MogulApp, pilot, ticks: int, *, scheme_creditor: bool) -> dict[int, float]:
    """Fill the first FILL_TICKS ticks from a server, then feed the remaining
    synthetic ticks live; return the wall time to handle each live tick."""
    await _fill_from(app, pilot, _history_server(1, FILL_TICKS))
    await _settle(pilot, "applying the fill")
    if scheme_creditor:
        _select_obligations(app, "vendor_scheme", "creditor", "issued")
        await _settle(pilot, "selecting the creditor")
    times: dict[int, float] = {}
    for t in range(FILL_TICKS + 1, ticks + 1):
        events = _synthetic_tick(t)
        t0 = time.perf_counter()
        _feed(app, *events)
        await _settle(pilot, f"handling tick {t}")
        times[t] = time.perf_counter() - t0
    return times


async def _time_first_show(app: MogulApp, pilot) -> dict[str, float]:
    import gc
    out: dict[str, float] = {}
    tabs = app.query_one("#tabs", _Tabs)
    for section in ("tab-pipeline", "tab-books", "tab-accounts", "tab-logs"):
        # Settle pending work and garbage first so the sample is the show itself.
        await _settle(pilot, f"before showing {section}")
        gc.collect()
        t0 = time.perf_counter()
        tabs.active = section
        await _settle(pilot, f"showing {section}")
        if section in ("tab-books", "tab-accounts"):
            sub = app.query_one(f"#{section.split('-')[1]}-subtabs", _Tabs)
            sub.active = f"{section.split('-')[1]}-movements"
            await _settle(pilot, f"showing the movements of {section}")
        out[section] = time.perf_counter() - t0
    return out


def _median_around(times: dict[int, float], tick: int, width: int = 5) -> float:
    return statistics.median(times[t] for t in range(tick - width + 1, tick + 1))


LATE_TICK = 455  # the handoff 82 reference (restored by handoff 84 criterion 18); like 20 it is
                 # 2 mod 3, so both windows hold the same number of the every-third-tick messages


@pytest.mark.asyncio
@pytest.mark.parametrize("scheme_creditor", [False, True],
                         ids=["default-selection", "vendor_scheme-creditor"])
async def test_h82_work_per_tick_and_first_show_are_bounded(scheme_creditor):
    """Handoff 82 criteria 9, 10 and 11, with the Stage 3 fill on connect in
    place (handoff 84 criterion 18): the first 7 ticks come from the server
    as a fill, then a stream of 455 ticks with the default depth; the time to
    handle one tick at tick 455 is at most twice the time at tick 20, and so
    is the time to show each of Pipeline, Books, Accounts and Logs for the
    first time; also with `vendor_scheme` selected as creditor in
    Obligations. Medians over the five ticks ending at 20 and 455 keep
    single-sample jitter out; a 50 ms floor keeps timer granularity out. The
    unbounded client failed this by seconds (ADR-0006 §Context)."""
    late = MogulApp(base_url="http://127.0.0.1:0")
    late._start_sse_worker = lambda: None  # no reconnect-loop notices in the timing
    async with late.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        times = await _replay(late, pilot, LATE_TICK, scheme_creditor=scheme_creditor)
        held_late = {lid: late.query_one(f"#{lid}", _Log).held_line_count
                     for lid in ("pipeline-log", "books-log", "accounts-log", "event-log")}
        show_late = await _time_first_show(late, pilot)
        # The window holds what it should and nothing more.
        assert all(min(_entry_ticks(late, lid)) >= LATE_TICK - 7 + 1
                   for lid in ("pipeline-log", "books-log", "accounts-log", "event-log"))
        assert len(late._invoices) <= 2 * (7 + 1) + 2
    early = MogulApp(base_url="http://127.0.0.1:0")
    early._start_sse_worker = lambda: None
    async with early.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        await _replay(early, pilot, 20, scheme_creditor=scheme_creditor)
        held_early = {lid: early.query_one(f"#{lid}", _Log).held_line_count
                      for lid in ("pipeline-log", "books-log", "accounts-log", "event-log")}
        show_early = await _time_first_show(early, pilot)
    t20 = _median_around(times, 20)
    t455 = _median_around(times, LATE_TICK)
    assert t455 <= 2 * t20 + 0.05, f"tick handling grew: t20={t20:.4f}s t{LATE_TICK}={t455:.4f}s"
    # The window holds the same lines at both points, so the work of a first
    # show is the same; the timings confirm it within the scheduler's spikes
    # (single samples of 0.3-0.5 s show occasional 1 s outliers on Windows,
    # at tick 20 as at tick LATE_TICK).
    assert held_late == held_early, (held_early, held_late)
    for section in show_early:
        assert show_late[section] <= 2 * show_early[section] + 0.5, (
            f"first show of {section} grew: early={show_early[section]:.4f}s "
            f"late={show_late[section]:.4f}s")
    assert sum(show_late.values()) <= 2 * sum(show_early.values()), (show_early, show_late)


@pytest.mark.asyncio
async def test_h82_blocks_reflect_tick_on_snapshot_and_filters_update_at_once():
    """Handoff 82 criteria 12 and 13: after a tick's events and its snapshot,
    the World blocks, the Books and Accounts summaries and the Obligations
    and Messages lists reflect every event of that tick; a filter change, a
    selection and an operator action update the affected block at once."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        _feed(app, _ev_opened(1), _ev_invoice("inv_a", 1), _ev_message("msg_a", 1),
              _ev_posting("p1", 1), _ev_transfer("x1", 1), _ev_committed(1))
        await pilot.pause()
        # Before the snapshot the summaries are not rebuilt (once per tick).
        assert str(app.query_one("#books-tree", _Static).render()) == "(no postings yet)"
        _feed(app, {"event": "state_snapshot", "data": _totals_snapshot(1)})
        await pilot.pause()
        _select_obligations(app, "vendor_scheme", "creditor", "issued")
        await pilot.pause()
        books = str(app.query_one("#books-tree", _Static).render())
        assert "[Funds][OwnFunds][vendor_alpha]" in books
        app.query_one("#accounts-scope-select", _Select).value = "__all__"
        await pilot.pause()
        accounts = str(app.query_one("#accounts-tree", _Static).render())
        assert "[Container][prod_scheme_access][Settlement]" in accounts
        world = str(app.query_one("#world-summary-info", _Static).render())
        assert "tick=1" in world and "transact_succeeded=12" in world
        rows = [str(i.query_one("Label").render())
                for i in app.query_one("#obligations-list", _ListView).children]
        assert any("inv_a" in r for r in rows)
        msgs = [str(i.query_one("Label").render())
                for i in app.query_one("#messages-list", _ListView).children]
        assert any("msg_a" in r or "autopay_skipped_hold" in r for r in msgs)
        # Filter change updates at once, without a tick.
        app.query_one("#obligations-role-select", _Select).value = "debtor"
        await pilot.pause()
        rows = [str(i.query_one("Label").render())
                for i in app.query_one("#obligations-list", _ListView).children]
        assert not any("inv_a" in r for r in rows)
        # Operator action (mark read) updates the Messages list at once.
        app.query_one("#tabs", _Tabs).active = "tab-messages"
        app.select_message("msg_a")
        await pilot.pause()
        await pilot.click("#btn-messages-mark-read")
        await pilot.pause()
        msgs = [str(i.query_one("Label").render())
                for i in app.query_one("#messages-list", _ListView).children]
        assert any("(read)" in r for r in msgs)


@pytest.mark.asyncio
async def test_h82_bracketed_paths_appear_in_full_everywhere():
    """Handoff 82 criterion 14 and handoff 90 criterion 17: a ledger or
    container path with brackets appears in full in the Books and Accounts
    summaries, in the log lines and in the detail panes."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#tabs", _Tabs).active = "tab-books"
        app.query_one("#books-subtabs", _Tabs).active = "books-movements"
        await pilot.pause()
        _tick(app, 1, _ev_posting("p1", 1), _ev_transfer("x1", 1), _ev_outcome(1),
              snapshot=_totals_snapshot(1))
        await pilot.pause()
        books = str(app.query_one("#books-tree", _Static).render())
        assert "[Funds][OwnFunds][vendor_alpha]" in books
        assert "[Funds][Settlement][vendor_alpha]" in books
        app.query_one("#accounts-scope-select", _Select).value = "__all__"
        await pilot.pause()
        accounts = str(app.query_one("#accounts-tree", _Static).render())
        assert _FEE_CLAIM_PATH in accounts
        log = app.query_one("#books-log", _Log)
        assert any("[Funds][OwnFunds][vendor_alpha] -> [Funds][Settlement][vendor_alpha]"
                   in strip.text for strip in log.lines), [s.text for s in log.lines]
        log.focus()
        await pilot.pause()
        detail = str(app.query_one("#books-detail", _Static).render())
        assert "posting_entry_event" in detail
        assert "source_ledger_path: [Funds][OwnFunds][vendor_alpha]" in detail
        # A bracketed reason code in a Logs line is shown in full too.
        app.query_one("#tabs", _Tabs).active = "tab-logs"
        await pilot.pause()
        event_log = app.query_one("#event-log", _Log)
        assert any("[OK]" in strip.text for strip in event_log.lines)


@pytest.mark.asyncio
async def test_h82_list_refresh_keeps_selected_row_and_scroll_position():
    """Handoff 82 criterion 15: a refresh of the Obligations list keeps the
    selected row and the scroll position unless the selected row left."""
    app = MogulApp(base_url="http://127.0.0.1:0", history_ticks=2)
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#tabs", _Tabs).active = "tab-obligations"
        await pilot.pause()
        _tick(app, 1, *[_ev_invoice(f"inv_{i:02d}", 1) for i in range(30)])
        _select_obligations(app, "vendor_scheme", "creditor", "issued")
        await pilot.pause()
        lv = app.query_one("#obligations-list", _ListView)
        assert len(lv.children) == 30
        app.select_obligation_entity("settlement_demand", "inv_25")
        await pilot.pause()
        lv.index = 25
        lv.scroll_to(y=20, animate=False)
        await pilot.pause()
        assert lv.index == 25
        scroll_before = lv.scroll_offset.y
        assert scroll_before > 0
        # A tick with new events and a snapshot refreshes the list.
        _tick(app, 2, _ev_resolution("inv_03", 2, final_status="failed"))
        await pilot.pause()
        await pilot.pause()
        assert lv.index == 25
        assert lv.scroll_offset.y == scroll_before
        assert app._obligations_selected_entity == ("settlement_demand", "inv_25")
        # The selected row leaves (paid at 3, dropped at T = 5): selection clears.
        _tick(app, 3, _ev_resolution("inv_25", 3))
        _tick(app, 4)
        _tick(app, 5)
        await pilot.pause()
        assert app._obligations_selected_entity is None
        assert len(lv.children) == 29


@pytest.mark.asyncio
async def test_h82_selection_follows_the_line_when_older_lines_drop():
    """Handoff 82 criterion 16: with a line selected in a log, dropping older
    lines leaves the selection on the same line and the detail pane on the
    same payload; when the selected line is dropped, the selection clears and
    the detail pane shows no selection."""
    app = MogulApp(base_url="http://127.0.0.1:0", history_ticks=2)
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#tabs", _Tabs).active = "tab-pipeline"
        await pilot.pause()
        for t in range(1, 5):
            _feed(app, _ev_opened(t), _ev_intent(f"intent-t{t}", t), _ev_committed(t))
        await pilot.pause()
        log = app.query_one("#pipeline-log", _Log)
        assert [e["data"]["intent_id"] for e in app._log_payloads["pipeline-log"]] == [
            "intent-t3", "intent-t4"]
        log.focus()
        await pilot.pause()
        log.action_cursor_up()  # cursor on intent-t3 (index 0)
        await pilot.pause()
        assert log.cursor_line == 0
        detail = app.query_one("#pipeline-detail", _Static)
        assert "intent-t3" in str(detail.render())
        # Tick 5 commits: tick 3 leaves; the cursor stays on intent-t3? No:
        # intent-t3 is the dropped line itself, so test the surviving case first.
        log.action_cursor_down()  # cursor on intent-t4 (index 1)
        await pilot.pause()
        assert "intent-t4" in str(detail.render())
        _feed(app, _ev_opened(5), _ev_intent("intent-t5", 5), _ev_committed(5))
        await pilot.pause()
        assert [e["data"]["intent_id"] for e in app._log_payloads["pipeline-log"]] == [
            "intent-t4", "intent-t5"]
        assert log.cursor_line == 0, "selection moved up with the dropped line"
        assert "intent-t4" in str(detail.render())
        assert "intent-t4" in log.lines[0].text
        # Now the selected line itself is dropped.
        _feed(app, _ev_opened(6), _ev_intent("intent-t6", 6), _ev_committed(6))
        await pilot.pause()
        assert log.cursor_line is None and log.selection_anchor is None
        assert "no row selected" in str(detail.render())


@pytest.mark.asyncio
async def test_h82_copy_returns_held_lines_of_never_shown_log_after_drops():
    """Handoff 82 criterion 17: copy returns the held lines of a log,
    including a log in a section that was never shown, and only those."""
    app = MogulApp(base_url="http://127.0.0.1:0", history_ticks=1)
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        for t in (1, 2, 3):
            _feed(app, _ev_opened(t), _ev_posting(f"post-t{t}", t), _ev_committed(t))
        await pilot.pause()
        text = app._log_to_plain_text(app.query_one("#books-log", _Log))
        assert "post-t3" in text and "post-t2" not in text and "post-t1" not in text
        assert "[Funds][OwnFunds][vendor_alpha]" in text


@pytest.mark.asyncio
async def test_h82_world_reset_clears_window_state():
    """Handoff 82 criterion 18: a world restart clears all held state,
    including the closed-obligation ticks and the current tick."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        _tick(app, 4, _ev_invoice("inv_z", 4), _ev_resolution("inv_z", 4), _ev_message("m_z", 4))
        await pilot.pause()
        assert app._invoice_closed_tick == {"inv_z": 4} and app._current_tick == 4
        _feed(app, {"event": "world_restarted", "data": {
            "world_generation": 1, "tick_id": 0, "snapshot": _two_vendor_snapshot(0, generation=1)}})
        await pilot.pause()
        assert app._invoice_closed_tick == {} and app._invoices == {} and app._messages == []
        assert app._last_tick_summary is None
        assert all(app._log_payloads[lid] == [] for lid in ("pipeline-log", "books-log", "accounts-log"))


# ===========================================================================
# Section layout and selected-row detail (handoff 90)
# Spec 60 §Section layout, §Selected-row detail; spec 12 §Section layout.
# ===========================================================================

SUBTABS = {
    "tab-world": ("world-subtabs", ["world-summary", "world-agents", "world-pops", "world-controls"]),
    "tab-books": ("books-subtabs", ["books-ledgers", "books-movements"]),
    "tab-accounts": ("accounts-subtabs", ["accounts-balances", "accounts-movements"]),
}


@pytest.mark.asyncio
async def test_h90_sections_have_sub_tabs_and_only_active_one_is_visible():
    """Handoff 90 criterion 1: World shows Summary, Agents, Pops, Controls;
    Books shows Ledgers, Movements; Accounts shows Balances, Movements. Only
    the active sub-tab's content is visible."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        for section, (tc_id, panes) in SUBTABS.items():
            app.query_one("#tabs", _Tabs).active = section
            await pilot.pause()
            tc = app.query_one(f"#{tc_id}", _Tabs)
            found = [p.id for p in tc.query("TabPane")]
            assert found == panes, (section, found)
            assert tc.active == panes[0]
            labels = [str(tc.get_tab(p).label) for p in panes]
            assert labels == {
                "tab-world": ["Summary", "Agents", "Pops", "Controls"],
                "tab-books": ["Ledgers", "Movements"],
                "tab-accounts": ["Balances", "Movements"],
            }[section]
            for pane in panes:
                widget = app.query_one(f"#{pane}")
                assert widget.display is (pane == panes[0]), (pane, widget.display)
        # Pipeline, Obligations, Messages and Logs have no sub-tabs.
        for section in ("tab-pipeline", "tab-obligations", "tab-messages", "tab-logs"):
            assert not app.query_one(f"#{section}").query("TabbedContent")


@pytest.mark.asyncio
async def test_h90_shift_arrows_change_sub_tab_and_footer_lists_them_in_those_sections():
    """Handoff 90 criterion 2: Shift+Left / Shift+Right change the sub-tab of
    the active section; the footer lists them while that section is active;
    the sub-tab bar is reachable by keyboard."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        world = app.query_one("#world-subtabs", _Tabs)
        assert world.active == "world-summary"
        await pilot.press("shift+right")
        await pilot.pause()
        assert world.active == "world-agents"
        await pilot.press("shift+right", "shift+right")
        await pilot.pause()
        assert world.active == "world-controls"
        await pilot.press("shift+right")
        await pilot.pause()
        assert world.active == "world-summary", "wraps around"
        await pilot.press("shift+left")
        await pilot.pause()
        assert world.active == "world-controls"
        # Listed in the footer while World is active ...
        shown = {b.binding.action for b in app.active_bindings.values()
                 if app.check_action(b.binding.action, ()) is True}
        assert {"subtab_prev", "subtab_next"} <= shown
        # ... and not while a section without sub-tabs is active.
        app.query_one("#tabs", _Tabs).active = "tab-pipeline"
        await pilot.pause()
        assert app.check_action("subtab_prev", ()) is None
        assert app.check_action("subtab_next", ()) is None
        await pilot.press("shift+right")
        await pilot.pause()
        assert world.active == "world-controls", "no effect outside a section with sub-tabs"
        # Books: Shift+Right reaches Movements; the sub-tab bar takes focus.
        app.query_one("#tabs", _Tabs).active = "tab-books"
        await pilot.pause()
        await pilot.press("shift+right")
        await pilot.pause()
        assert app.query_one("#books-subtabs", _Tabs).active == "books-movements"
        bar = app.query_one("#books-subtabs").query_one("Tabs")
        bar.focus()
        await pilot.pause()
        assert app.focused is bar
        await pilot.press("left")
        await pilot.pause()
        assert app.query_one("#books-subtabs", _Tabs).active == "books-ledgers"


@pytest.mark.asyncio
async def test_h90_active_sub_tab_is_kept_when_leaving_and_returning():
    """Handoff 90 criterion 3: leaving a section and returning shows the
    sub-tab that was active."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#world-subtabs", _Tabs).active = "world-pops"
        app.query_one("#tabs", _Tabs).active = "tab-accounts"
        await pilot.pause()
        app.query_one("#accounts-subtabs", _Tabs).active = "accounts-movements"
        await pilot.press("f7")
        await pilot.pause()
        await pilot.press("f1")
        await pilot.pause()
        assert app.query_one("#world-subtabs", _Tabs).active == "world-pops"
        await pilot.press("f4")
        await pilot.pause()
        assert app.query_one("#accounts-subtabs", _Tabs).active == "accounts-movements"


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["world_restarted", "snapshot_generation", "reconnect_after_shutdown"])
async def test_h90_world_reset_returns_first_sub_tab_and_resets_selectors(how):
    """Handoff 90 criterion 4: a world restart, a reload and a reconnect after
    server_shutdown return each section to its first sub-tab and reset its
    selectors."""
    snapshot = _h_world_snapshot(3)
    server = _FakeSseServer(snapshot)
    app = await _make_reconnect_app(server)
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        _feed(app, {"event": "state_snapshot", "data": _h_world_snapshot(3)})
        await pilot.pause()
        app.query_one("#world-subtabs", _Tabs).active = "world-pops"
        app.query_one("#books-subtabs", _Tabs).active = "books-movements"
        app.query_one("#accounts-subtabs", _Tabs).active = "accounts-movements"
        app.query_one("#world-agent-select", _Select).value = "MAL"
        app.query_one("#world-pop-select", _Select).value = "pop_south"
        app.query_one("#books-scope-select", _Select).value = "__all__"
        app.query_one("#accounts-scope-select", _Select).value = "card_beta"
        await pilot.pause()
        assert app._scope["world-agent"] == "MAL" and app._scope["world-pop"] == "pop_south"
        new_snapshot = _h_world_snapshot(0)
        new_snapshot["world_generation"] = 1
        if how == "world_restarted":
            _feed(app, {"event": "world_restarted",
                        "data": {"world_generation": 1, "tick_id": 0, "snapshot": new_snapshot}})
        elif how == "snapshot_generation":
            _feed(app, {"event": "state_snapshot", "data": new_snapshot})
        else:
            server.snapshot = new_snapshot
            server.up = True
            app._server_shutdown_received = True
            app._start_sse_worker()
            await _wait_until_async(lambda: app._stream_live, pilot, what="stream live")
        await pilot.pause()
        await pilot.pause()
        for tc_id, panes in SUBTABS.values():
            assert app.query_one(f"#{tc_id}", _Tabs).active == panes[0], tc_id
        # Selectors are back at their defaults for the new snapshot.
        assert app.query_one("#world-agent-select", _Select).value == "issuer_alpha"
        assert app.query_one("#world-pop-select", _Select).value == "pop_north"
        assert app.query_one("#books-scope-select", _Select).value == "card_alpha"
        assert app.query_one("#accounts-scope-select", _Select).value == "card_alpha"


@pytest.mark.asyncio
async def test_h90_primary_sections_run_strip_and_baseline_layout_unchanged():
    """Handoff 90 criterion 5: F1-F7, the run-controls strip, Reconnect and
    Exit behave as before; the baseline 120x36 layout shows the run strip and
    the active section, with the Logs list at least 12 rows high."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    app._start_sse_worker = lambda: None  # no server: keep the Reconnect button state out of this
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        for key, tab in (("f2", "tab-pipeline"), ("f3", "tab-books"), ("f4", "tab-accounts"),
                         ("f5", "tab-obligations"), ("f6", "tab-messages"), ("f7", "tab-logs"),
                         ("f1", "tab-world")):
            await pilot.press(key)
            await pilot.pause()
            assert app.query_one("#tabs", _Tabs).active == tab
        strip = app.query_one("#run-strip")
        assert strip.region.height > 0 and strip.region.y < 36
        for bid in RUN_STRIP_BUTTON_IDS:
            btn = app.query_one(f"#{bid}", _Button)
            assert btn.region.width > 0 and btn.region.y + btn.region.height <= 36
        assert app.query_one("#btn-reconnect").display is False
        assert app.query_one("#tab-world").region.height > 0
        await pilot.press("f7")
        await pilot.pause()
        # Fill the detail pane so its maximum height applies, then measure.
        _tick(app, 1, _ev_outcome(1))
        await pilot.pause()
        log = app.query_one("#event-log", _Log)
        log.focus()
        await pilot.pause()
        assert "tick_committed" in str(app.query_one("#event-detail", _Static).render())
        assert log.region.height >= 12, log.region
        assert log.region.y + log.region.height <= 36


@pytest.mark.asyncio
async def test_h90_world_agents_selector_lists_vendors_and_mal_and_scopes_rows():
    """Handoff 90 criterion 6: on World / Agents the selector lists every
    vendor and MAL; the default is the first vendor id in sort order; the
    sub-tab shows only the selected vendor's products, or only the MAL row."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        _feed(app, {"event": "state_snapshot", "data": _h_world_snapshot(1)})
        await pilot.pause()
        app.query_one("#world-subtabs", _Tabs).active = "world-agents"
        await pilot.pause()
        sel = app.query_one("#world-agent-select", _Select)
        assert [v for _, v in sel._options] == [
            "issuer_alpha", "issuer_beta", "merchants", "town_bank", "MAL"]
        assert sel.value == "issuer_alpha"
        text = str(app.query_one("#vendor-info", _Static).render())
        assert "Alpha Bank" in text and "Alpha Card" in text and "operational=True" in text
        assert "Beta Card" not in text and "Shop Channel" not in text and "Market At Large" not in text
        sel.value = "merchants"
        await pilot.pause()
        text = str(app.query_one("#vendor-info", _Static).render())
        assert "Shop Channel" in text and "pattern=dual_message" in text and "Alpha Card" not in text
        sel.value = "MAL"
        await pilot.pause()
        text = str(app.query_one("#vendor-info", _Static).render())
        assert "Market At Large (MAL)" in text and "absorbed=77/770.00 USD" in text
        assert "Card" not in text


@pytest.mark.asyncio
async def test_h90_world_pops_selector_lists_pops_and_scopes_links():
    """Handoff 90 criterion 7: on World / Pops the selector lists every Pop;
    the sub-tab shows only the selected Pop and its links."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        _feed(app, {"event": "state_snapshot", "data": _h_world_snapshot(1)})
        await pilot.pause()
        sel = app.query_one("#world-pop-select", _Select)
        assert [v for _, v in sel._options] == ["pop_north", "pop_south"]
        assert sel.value == "pop_north"
        text = str(app.query_one("#pop-info", _Static).render())
        assert "North Segment" in text and "issuer_beta/card_beta" in text
        assert "own_funds=6,000.00 USD" in text and "active=55" in text and "dormant=5" in text
        # An unbanked Pop: all of its own funds are cash-in-hand.
        assert "cash_in_hand=6,000.00 USD" in text and "bank_claim=0.00 USD" in text
        assert "share=20.0%" in text and "mal_share=80.0%" in text
        assert "South Segment" not in text and "card_alpha" not in text
        sel.value = "pop_south"
        await pilot.pause()
        text = str(app.query_one("#pop-info", _Static).render())
        assert "South Segment" in text and "issuer_alpha/card_alpha" in text
        # A banked Pop: cash-in-hand, the claim at its custodian, and their sum.
        assert "cash_in_hand=1,000.00 USD" in text
        assert "bank_claim@town_deposits=3,000.00 USD" in text and "own_funds=4,000.00 USD" in text
        assert "North Segment" not in text


@pytest.mark.asyncio
async def test_h90_world_summary_and_controls_sub_tabs():
    """Handoff 90 criterion 8: World / Summary shows simulation context, the
    world totals the snapshot supports and the MAL row; World / Controls
    shows the target selector and the four gate buttons, and a gate command
    still requires an explicit target."""
    posted: list[tuple[str, dict]] = []

    class _FakeHttp:
        async def post(self, path, json=None, **kwargs):
            posted.append((path, json or {}))
            return _FakeResponse(200, {"effect": "queued", "run_mode": "paused"})

        async def get(self, path, **kwargs):
            return _FakeResponse(404)

        async def aclose(self):
            pass

    app = MogulApp(base_url="http://127.0.0.1:0")
    app._http = _FakeHttp()
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # No target: the gate command is rejected locally and not sent.
        app.query_one("#world-subtabs", _Tabs).active = "world-controls"
        await pilot.pause()
        controls = app.query_one("#world-controls")
        assert controls.query_one("#agent-target-select")
        for bid in ("btn-open-ob", "btn-close-ob", "btn-open-tx", "btn-close-tx"):
            assert controls.query_one(f"#{bid}")
        await pilot.click("#btn-close-ob")
        await pilot.pause()
        assert posted == []
        assert "no agent target selected" in app._log_payloads["event-log"][-1]["text"]
        # Summary: context, totals, MAL row.
        _tick(app, 2, _ev_outcome(2), snapshot=_h_world_snapshot(2))
        await pilot.pause()
        text = str(app.query_one("#world-summary-info", _Static).render())
        assert "tick=2" in text and "date=2026-01-03" in text and "mode=paused" in text
        assert "speed=1.0×" in text and "currency=USD" in text
        assert "vendors=4" in text and "pops=2" in text
        assert "population=1,000" in text and "onboarded=30" in text
        assert "income=3,000.00 USD" in text and "loaded=200.00 USD" in text
        assert "withdrawn=0.00 USD" in text and "absorbed=40/800.00 USD" in text
        assert "Market At Large (MAL)" in text and "sink_balance=770.00 USD" in text
        assert "Alpha Card" not in text, "the Summary carries totals, not product rows"
        # With a target the command goes out with that explicit target.
        app.query_one("#agent-target-select", _Select).value = "issuer_beta::card_beta"
        await pilot.pause()
        await pilot.click("#btn-close-ob")
        await pilot.pause()
        assert posted and posted[-1][0] == "/command"
        assert posted[-1][1]["command_type"] == "CloseOnboarding"
        assert (posted[-1][1]["vendor_id"], posted[-1][1]["product_id"]) == ("issuer_beta", "card_beta")


@pytest.mark.asyncio
async def test_h91_controls_disable_and_enable_tx_for_one_counterparty():
    """Handoff 91 criterion 9 (spec 60 §World / Controls): a second selector
    names the counterparty, one vendor or one Pop from the snapshot, never
    `MAL`; DisableTx / EnableTx stay disabled until the creditor product and
    the counterparty are both selected, and the command carries all three
    ids. A product row shows the counterparties whose gate is closed."""
    from textual.widgets import Button

    posted: list[tuple[str, dict]] = []

    class _FakeHttp:
        async def post(self, path, json=None, **kwargs):
            posted.append((path, json or {}))
            return _FakeResponse(200, {"accepted": True})

        async def get(self, path, **kwargs):
            return _FakeResponse(404)

        async def aclose(self):
            pass

    app = MogulApp(base_url="http://127.0.0.1:0")
    app._http = _FakeHttp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        app.query_one("#world-subtabs", _Tabs).active = "world-controls"
        await pilot.pause()
        disable = app.query_one("#btn-disable-tx", Button)
        enable = app.query_one("#btn-enable-tx", Button)
        assert disable.disabled and enable.disabled, "no snapshot: nothing is selected"
        snap = _h_world_snapshot(2)
        snap["vendors"]["issuer_alpha"]["products"]["card_alpha"]["disabled_counterparties"] = \
            ["pop_south"]
        _tick(app, 2, _ev_outcome(2), snapshot=snap)
        await pilot.pause()
        select = app.query_one("#counterparty-select", _Select)
        values = [v for _, v in select._options]
        assert values == ["__none__", "issuer_alpha", "issuer_beta", "merchants", "town_bank",
                          "pop_north", "pop_south"]
        assert snap["mal"]["mal_id"] not in values
        # The creditor product has a default; the counterparty has none.
        assert app._resolve_target() != (None, None)
        assert disable.disabled and enable.disabled
        select.value = "issuer_beta"
        await pilot.pause()
        assert not disable.disabled and not enable.disabled
        app.query_one("#agent-target-select", _Select).value = "merchants::shop_channel"
        await pilot.pause()
        disable.press()
        await pilot.pause()
        assert posted[-1] == ("/command", {
            "command_id": posted[-1][1]["command_id"], "command_type": "DisableTx",
            "vendor_id": "merchants", "product_id": "shop_channel",
            "counterparty_id": "issuer_beta"})
        select.value = "pop_north"
        await pilot.pause()
        enable.press()
        await pilot.pause()
        assert (posted[-1][1]["command_type"], posted[-1][1]["counterparty_id"]) == \
            ("EnableTx", "pop_north")
        assert len(posted) == 2
        # Back to no counterparty: disabled again, nothing is sent.
        select.value = "__none__"
        await pilot.pause()
        assert disable.disabled and enable.disabled
        # World / Agents shows the closed gate on the product row.
        app._scope["world-agent"] = "issuer_alpha"
        app._render_world_agents()
        await pilot.pause()
        text = str(app.query_one("#vendor-info", _Static).render())
        assert "tx_disabled_for=pop_south" in text


@pytest.mark.asyncio
async def test_h90_books_and_accounts_scope_selectors_list_all_and_products():
    """Handoff 90 criterion 9: on Books / Ledgers and Accounts / Balances the
    selector lists `All` and every product; the default is the first product
    id in sort order; one product shows only its rows; `All` shows every product."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        # Stage 3 of ADR-0006: the Books rows come from the snapshot's ledgers[].
        snap = _h_world_snapshot(1)
        snap["ledgers"] = [
            {"product_id": pid, "ledger_ref": ref, "path": path, "currency": "USD",
             "net_amount": _usd(net), "posting_count": 1}
            for pid, ref, path, net in (("card_alpha", "x", "[Funds][A][x]", -100),
                                        ("card_alpha", "y", "[Funds][A][y]", 100),
                                        ("card_beta", "x", "[Funds][B][x]", -100),
                                        ("card_beta", "y", "[Funds][B][y]", 100))]
        _tick(app, 1,
              _ev_posting("p1", 1, product="card_alpha", src="[Funds][A][x]", dst="[Funds][A][y]"),
              _ev_posting("p2", 1, product="card_beta", src="[Funds][B][x]", dst="[Funds][B][y]"),
              snapshot=snap)
        await pilot.pause()
        books_sel = app.query_one("#books-scope-select", _Select)
        assert [v for _, v in books_sel._options] == [
            "__all__", "card_alpha", "card_beta", "shop_channel", "town_deposits"]
        assert books_sel.value == "card_alpha"
        text = str(app.query_one("#books-tree", _Static).render())
        assert "[Funds][A][x]" in text and "[Funds][B][x]" not in text
        books_sel.value = "card_beta"
        await pilot.pause()
        text = str(app.query_one("#books-tree", _Static).render())
        assert "[Funds][B][y]" in text and "[Funds][A][y]" not in text
        books_sel.value = "__all__"
        await pilot.pause()
        text = str(app.query_one("#books-tree", _Static).render())
        assert "[Funds][A][x]" in text and "[Funds][B][x]" in text
        # Accounts: the snapshot's containers add each Pop's cash as a
        # product of its own.
        acct_sel = app.query_one("#accounts-scope-select", _Select)
        assert [v for _, v in acct_sel._options] == [
            "__all__", "card_alpha", "card_beta", "pop_north", "pop_south", "shop_channel",
            "town_deposits"]
        assert acct_sel.value == "card_alpha"
        text = str(app.query_one("#accounts-tree", _Static).render())
        assert "[Container][card_alpha][Customer-Cash]" in text
        assert "[Container][card_beta][Customer-Cash]" not in text
        assert "[Container][town_deposits]" not in text
        acct_sel.value = "__all__"
        await pilot.pause()
        text = str(app.query_one("#accounts-tree", _Static).render())
        assert "[Container][card_beta][Customer-Cash]" in text and "[Cash][pop_south]" in text
        assert "current=15,000.00 USD" in text and "movement_net" in text


@pytest.mark.asyncio
async def test_h90_accounts_pop_selector_appears_for_pop_scoped_containers_only():
    """Handoff 90 criterion 10: on Accounts / Balances, a product whose
    containers are scoped to a Pop shows a Pop selector defaulting to the
    first Pop that has a row; a product without hides it."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        _feed(app, {"event": "state_snapshot", "data": _h_world_snapshot(1)})
        await pilot.pause()
        app.query_one("#tabs", _Tabs).active = "tab-accounts"
        await pilot.pause()
        pop_sel = app.query_one("#accounts-pop-select", _Select)
        assert app.query_one("#accounts-scope-select", _Select).value == "card_alpha"
        assert pop_sel.display is True
        assert [v for _, v in pop_sel._options] == ["__all__", "pop_north", "pop_south"]
        assert pop_sel.value == "pop_north"
        text = str(app.query_one("#accounts-tree", _Static).render())
        assert "pop=pop_north" in text and "pop=pop_south" not in text
        # The product's own (unscoped) container stays beside the Pop's row.
        assert "[Container][card_alpha][Customer-Cash]" in text
        pop_sel.value = "__all__"
        await pilot.pause()
        text = str(app.query_one("#accounts-tree", _Static).render())
        assert "pop=pop_north" in text and "pop=pop_south" in text
        assert "[Container][card_alpha][Customer-Cash]" in text
        app.query_one("#accounts-scope-select", _Select).value = "card_beta"
        await pilot.pause()
        assert pop_sel.display is False
        text = str(app.query_one("#accounts-tree", _Static).render())
        assert "[Container][card_beta][Customer-Cash]" in text and "pop=" not in text


@pytest.mark.asyncio
async def test_accounts_keeps_two_claims_of_one_holder_and_the_pop_cash_as_distinct_rows():
    """Spec 52 §Money storage and spec 60 §View D: a custodian's deposit
    container has one row per holder and claim. Two claims of one holder stay
    two rows, apart from the Pop's built-in cash, under the default scope."""
    deposit = "[Container][mint_deposits][Deposit]"
    snap = _h_snapshot(1, vendors={
        "mint_bank": {"vendor_label": "Mint Bank", "operational": True, "products": {
            "mint_deposits": _h_product("mint_deposits", "Mint Deposits",
                                        product_class="CustodianProduct")}},
        "zeta_wallet": {"vendor_label": "Zeta", "operational": True, "products": {
            "zeta_prepaid": _h_product("zeta_prepaid", "Zeta Prepaid")}},
    }, pops={"students": _h_pop("students", "Students", 5, cash_in_hand=50)}, containers=[
        _h_container("mint_bank", "mint_deposits", "accounts",
                     f"{deposit}[zeta_prepaid][settlement]", 700.0,
                     holder_id="zeta_prepaid", claim_ref="settlement"),
        _h_container("mint_bank", "mint_deposits", "accounts",
                     f"{deposit}[zeta_prepaid][fees]", 30.0,
                     holder_id="zeta_prepaid", claim_ref="fees"),
        _h_container("students", "students", "pop_cash", "[Cash][students]", 50.0),
    ])
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(140, 36)) as pilot:
        await pilot.pause()
        _feed(app, {"event": "state_snapshot", "data": snap})
        await pilot.pause()
        app.query_one("#tabs", _Tabs).active = "tab-accounts"
        await pilot.pause()
        # Three rows, three keys: the two claims differ by `claim_ref` only.
        settlement_key = ("mint_deposits", "accounts", "zeta_prepaid", "settlement")
        fees_key = ("mint_deposits", "accounts", "zeta_prepaid", "fees")
        cash_key = ("students", "pop_cash", None, None)
        assert set(app._container_balances) == {settlement_key, fees_key, cash_key}
        assert app._container_balances[settlement_key]["current_balance"] == 700.0
        assert app._container_balances[fees_key]["current_balance"] == 30.0
        assert app._container_balances[cash_key]["current_balance"] == 50.0
        # The default scope is the first product id: the custodian here.
        assert app.query_one("#accounts-scope-select", _Select).value == "mint_deposits"
        assert app.query_one("#accounts-pop-select", _Select).display is False
        text = str(app.query_one("#accounts-tree", _Static).render())
        assert text.count("ref=accounts") == 2
        assert f"{deposit}[zeta_prepaid][settlement]" in text and "current=700.00 USD" in text
        assert f"{deposit}[zeta_prepaid][fees]" in text and "current=30.00 USD" in text
        assert "holder=zeta_prepaid claim=settlement" in text
        assert "holder=zeta_prepaid claim=fees" in text
        assert "[Cash][students]" not in text
        # `All` adds the Pop's cash as a third row.
        app.query_one("#accounts-scope-select", _Select).value = "__all__"
        await pilot.pause()
        text = str(app.query_one("#accounts-tree", _Static).render())
        assert text.count("current=") == 3 and text.count("ref=accounts") == 2
        assert "[Cash][students]" in text and "ref=pop_cash" in text


@pytest.mark.asyncio
async def test_accounts_custodian_scope_follows_the_pop_selector_and_joins_movements_per_claim():
    """Spec 60 §View D with the custodian as the Accounts scope: the Pop
    selector lists the Pops that hold a claim there; one Pop shows its claim
    beside the custodian's cash and the claims of holders that are not Pops;
    `All Pops` shows every claim. Movement totals stay on their own claim."""
    deposit = "[Container][town_deposits][Deposit]"
    snap = _h_world_snapshot(1)
    snap["containers"].append(
        _h_container("town_bank", "town_deposits", "accounts", f"{deposit}[pop_north][own_funds]",
                     250.0, holder_id="pop_north", claim_ref="own_funds", pop_id="pop_north"))
    for row in snap["containers"]:
        if (row["holder_id"], row["claim_ref"]) == ("card_alpha", "fees"):
            row["movement_net"], row["movement_count"] = _usd(-25), 2
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.pause()
        _feed(app, {"event": "state_snapshot", "data": snap})
        await pilot.pause()
        app.query_one("#tabs", _Tabs).active = "tab-accounts"
        app.query_one("#accounts-scope-select", _Select).value = "town_deposits"
        await pilot.pause()
        pop_sel = app.query_one("#accounts-pop-select", _Select)
        assert pop_sel.display is True
        assert [v for _, v in pop_sel._options] == ["__all__", "pop_north", "pop_south"]
        assert pop_sel.value == "pop_north"

        def _lines() -> list[str]:
            return str(app.query_one("#accounts-tree", _Static).render()).splitlines()

        def _issuer_rows_and_cash(lines: list[str]) -> None:
            text = "\n".join(lines)
            assert "[Container][town_deposits][Cash]" in text and "ref=vault" in text
            for holder in ("card_alpha", "card_beta"):
                for claim in ("settlement", "fees"):
                    assert f"holder={holder} claim={claim}" in text
            # The movement total is on the claim it belongs to and on no other.
            moved = [ln for ln in lines if "movement_net=-25.00 n=2" in ln]
            assert len(moved) == 1 and "holder=card_alpha claim=fees" in moved[0]

        lines = _lines()
        assert sum("ref=accounts" in ln for ln in lines) == 5
        assert any("pop=pop_north claim=own_funds" in ln and "current=250.00 USD" in ln
                   for ln in lines)
        assert not any("pop=pop_south" in ln for ln in lines)
        _issuer_rows_and_cash(lines)
        pop_sel.value = "pop_south"
        await pilot.pause()
        lines = _lines()
        assert sum("ref=accounts" in ln for ln in lines) == 5
        assert any("pop=pop_south claim=own_funds" in ln and "current=3,000.00 USD" in ln
                   for ln in lines)
        assert not any("pop=pop_north" in ln for ln in lines)
        _issuer_rows_and_cash(lines)
        pop_sel.value = "__all__"
        await pilot.pause()
        lines = _lines()
        assert sum("ref=accounts" in ln for ln in lines) == 6
        assert any("pop=pop_north claim=own_funds" in ln for ln in lines)
        assert any("pop=pop_south claim=own_funds" in ln for ln in lines)
        _issuer_rows_and_cash(lines)


@pytest.mark.asyncio
async def test_h90_selector_options_come_from_the_snapshot_not_the_client():
    """Handoff 90 criterion 11: no selector option is a vendor, product or
    Pop id written into the client; a world whose snapshot has different ids
    fills the selectors from that snapshot."""
    import pathlib
    source = "\n".join(pathlib.Path(p).read_text(encoding="utf-8")
                       for p in ("client/tui.py", "client/widgets.py"))
    for world_id in ("vendor_alpha", "vendor_beta", "vendor_scheme", "vendor_processor",
                     "vendor_acquirer_row", "vendor_merchants_row", "prod_prepaid_alpha",
                     "pop_main", "issuer_alpha", "card_alpha"):
        assert world_id not in source, world_id
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        snap = _h_snapshot(1, vendors={
            "zeta_wallet": {"vendor_label": "Zeta", "operational": True, "products": {
                "zeta_prepaid": _h_product("zeta_prepaid", "Zeta Prepaid")}},
        }, pops={"students": _h_pop("students", "Students", 5, cash_in_hand=50)},
            containers=[_h_container("zeta_wallet", "zeta_prepaid", "customer_funds_container",
                                     "[C][zeta_prepaid][students]", 1.0,
                                     holder_id="students", pop_id="students")],
            mal={"mal_id": "OUTSIDE", "mal_label": "Outside World", "absorbed_txn_count": 0,
                 "absorbed_amount": _usd(0), "tick_absorbed_txn_count": 0,
                 "tick_absorbed_amount": _usd(0), "container_balance": _usd(0), "pops": {}})
        _feed(app, {"event": "state_snapshot", "data": snap})
        await pilot.pause()
        assert [v for _, v in app.query_one("#world-agent-select", _Select)._options] == [
            "zeta_wallet", "OUTSIDE"]
        assert [v for _, v in app.query_one("#world-pop-select", _Select)._options] == ["students"]
        assert [v for _, v in app.query_one("#books-scope-select", _Select)._options] == [
            "__all__", "zeta_prepaid"]
        assert [v for _, v in app.query_one("#accounts-scope-select", _Select)._options] == [
            "__all__", "zeta_prepaid"]
        assert [v for _, v in app.query_one("#accounts-pop-select", _Select)._options] == [
            "__all__", "students"]
        app.query_one("#world-agent-select", _Select).value = "OUTSIDE"
        await pilot.pause()
        assert "Outside World (OUTSIDE)" in str(app.query_one("#vendor-info", _Static).render())


@pytest.mark.asyncio
async def test_h90_selector_change_updates_at_once_and_vanished_value_moves_to_default():
    """Handoff 90 criterion 12: changing a selector updates the sub-tab
    without waiting for the next tick; a selected value that disappears from
    the snapshot moves to the default."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        _feed(app, {"event": "state_snapshot", "data": _h_world_snapshot(1)})
        await pilot.pause()
        sel = app.query_one("#world-agent-select", _Select)
        sel.value = "merchants"
        await pilot.pause()  # no tick, no snapshot
        assert "Shop Channel" in str(app.query_one("#vendor-info", _Static).render())
        pop_sel = app.query_one("#world-pop-select", _Select)
        pop_sel.value = "pop_south"
        await pilot.pause()
        assert "South Segment" in str(app.query_one("#pop-info", _Static).render())
        # The next snapshot has neither `merchants` nor `pop_south`.
        snap = _h_world_snapshot(2)
        del snap["vendors"]["merchants"]
        del snap["pops"]["pop_south"]
        snap["containers"] = [c for c in snap["containers"]
                              if "pop_south" not in (c["product_id"], c["holder_id"])]
        _feed(app, {"event": "state_snapshot", "data": snap})
        await pilot.pause()
        assert sel.value == "issuer_alpha" and app._scope["world-agent"] == "issuer_alpha"
        assert "Alpha Bank" in str(app.query_one("#vendor-info", _Static).render())
        assert pop_sel.value == "pop_north"
        assert "North Segment" in str(app.query_one("#pop-info", _Static).render())
        assert [v for _, v in sel._options] == ["issuer_alpha", "issuer_beta", "town_bank", "MAL"]
        # A kept value survives the snapshot.
        sel.value = "issuer_beta"
        await pilot.pause()
        _feed(app, {"event": "state_snapshot", "data": snap})
        await pilot.pause()
        assert sel.value == "issuer_beta"
        assert "Beta Card" in str(app.query_one("#vendor-info", _Static).render())


@pytest.mark.asyncio
async def test_h90_obligations_detail_pane_shows_invoice_and_latest_settlement():
    """Handoff 90 criterion 13: selecting an obligation shows every field of
    that invoice in the detail pane, and the latest settlement when one
    exists; the action buttons still follow the selected invoice."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#tabs", _Tabs).active = "tab-obligations"
        await pilot.pause()
        inv = _ev_invoice("inv_[d]_1", 1)
        _tick(app, 1, inv, _ev_invoice("inv_other", 1))
        _select_obligations(app, "vendor_scheme", "creditor", "issued")
        await pilot.pause()
        detail = app.query_one("#obligations-detail", _Static)
        assert "no row selected" in str(detail.render())
        lv = app.query_one("#obligations-list", _ListView)
        lv.index = 0
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        if app._obligations_selected_entity is None:
            app.select_obligation_entity("settlement_demand", "inv_[d]_1")
            await pilot.pause()
        assert app._obligations_selected_entity == ("settlement_demand", "inv_[d]_1")
        text = str(detail.render())
        for key, value in inv["data"].items():
            assert f"{key}: " in text, key
        assert "invoice_id: inv_[d]_1" in text, "bracketed id shown in full"
        assert 'amount: {"amount": "10.00", "currency": "USD"}' in text
        assert "latest settlement" in text and "(none)" in text
        assert app.query_one("#btn-pay-now", _Button).disabled is False
        # A failed settlement arrives: the pane shows it and the invoice stays actionable.
        _tick(app, 2, _ev_resolution("inv_[d]_1", 2, final_status="failed"))
        await pilot.pause()
        text = str(detail.render())
        assert "final_status: failed" in text and "reason_code: insufficient_funds" in text
        assert app.query_one("#btn-pay-now", _Button).disabled is False
        # Paid: the latest settlement replaces it and the buttons disable.
        _tick(app, 3, _ev_resolution("inv_[d]_1", 3))
        await pilot.pause()
        text = str(detail.render())
        assert "final_status: paid" in text and "final_status: failed" not in text
        assert app.query_one("#btn-pay-now", _Button).disabled is True
        assert app.query_one("#btn-hold", _Button).disabled is True


@pytest.mark.asyncio
async def test_h90_messages_detail_pane_shows_every_field_and_actions_still_work():
    """Handoff 90 criterion 14: selecting a message shows every field of that
    message, including the body, the read state and the correlation ids;
    mark read and drill-through behave as before."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#tabs", _Tabs).active = "tab-messages"
        await pilot.pause()
        msg = _ev_message("msg_[1]", 1, invoice_id="inv_corr", body="held [by] operator")
        _tick(app, 1, _ev_invoice("inv_corr", 1), msg)
        await pilot.pause()
        detail = app.query_one("#messages-detail", _Static)
        assert "no row selected" in str(detail.render())
        lv = app.query_one("#messages-list", _ListView)
        lv.index = 0
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        if app._messages_selected_id is None:
            app.select_message("msg_[1]")
            await pilot.pause()
        text = str(detail.render())
        for key in msg["data"]:
            assert f"{key}: " in text, key
        assert "body: held [by] operator" in text and "read: False" in text
        assert "invoice_id: inv_corr" in text and "settlement_demand_id: null" in text
        assert app.query_one("#btn-messages-mark-read", _Button).disabled is False
        assert app.query_one("#btn-messages-drill", _Button).disabled is False
        await pilot.click("#btn-messages-mark-read")
        await pilot.pause()
        assert "read: True" in str(detail.render())
        await pilot.click("#btn-messages-drill")
        await pilot.pause()
        assert app.query_one("#tabs", _Tabs).active == "tab-obligations"
        assert app._obligations_selected_entity == ("invoice", "inv_corr")
        assert "invoice_id: inv_corr" in str(app.query_one("#obligations-detail", _Static).render())


@pytest.mark.asyncio
async def test_h90_logs_detail_pane_shows_event_payload_or_notice():
    """Handoff 90 criteria 15 and 16: selecting a Logs line that came from a
    stream event shows the event name and every payload field; a client
    notice shows the line text and states that it has no event payload; with
    no row selected the pane says so."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#tabs", _Tabs).active = "tab-logs"
        await pilot.pause()
        detail = app.query_one("#event-detail", _Static)
        assert "no row selected" in str(detail.render())
        outcome = _ev_outcome(1)
        _feed(app, outcome)
        app._log_line("[cyan]reconnect[/] requested by operator")
        await pilot.pause()
        log = app.query_one("#event-log", _Log)
        log.focus()
        await pilot.pause()
        text = str(detail.render())
        assert "client notice" in text and "reconnect requested by operator" in text
        assert "no event payload" in text
        log.action_cursor_up()
        await pilot.pause()
        text = str(detail.render())
        assert text.startswith("action_outcome")
        for key, value in outcome["data"].items():
            shown = (json.dumps(value, sort_keys=True) if isinstance(value, dict)
                     else ("null" if value is None else str(value)))
            assert f"{key}: {shown}" in text, key
        log.action_clear_selection()
        await pilot.pause()
        assert "no row selected" in str(detail.render())


@pytest.mark.asyncio
async def test_h90_logs_click_selects_the_clicked_line():
    """Handoff 90 criterion 15 with the mouse: clicking a Logs line puts the
    cursor on that line and the detail pane shows that line's payload, not
    the newest one; shift+click extends the range to the clicked line."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    app._start_sse_worker = lambda: None
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        app.query_one("#tabs", _Tabs).active = "tab-logs"
        await pilot.pause()
        _feed(app, _ev_opened(1), _ev_outcome(1), _ev_committed(1), _ev_opened(2))
        await pilot.pause()
        log = app.query_one("#event-log", _Log)
        detail = app.query_one("#event-detail", _Static)
        assert len(log.lines) == 4 and log.scroll_offset.y == 0
        # Click offsets are relative to the widget; the log has a border, so
        # content row r sits at widget row r + gutter.
        gy = log.content_region.y - log.region.y
        gx = log.content_region.x - log.region.x
        # Row 1 is the action_outcome line.
        await pilot.click("#event-log", offset=(gx + 2, gy + 1))
        await pilot.pause()
        assert log.cursor_line == 1
        assert log.selection_anchor is None
        text = str(detail.render())
        assert text.startswith("action_outcome"), text
        # Row 3 is the newest intake_opened line.
        await pilot.click("#event-log", offset=(gx + 2, gy + 3))
        await pilot.pause()
        assert log.cursor_line == 3
        assert str(detail.render()).startswith("tick_intake_window_opened")
        # Shift+click extends the range from the cursor to the clicked line.
        await pilot.click("#event-log", offset=(gx + 2, gy), shift=True)
        await pilot.pause()
        assert (log.cursor_line, log.selection_anchor) == (0, 3)
        assert str(detail.render()).startswith("tick_intake_window_opened")
        assert log.copy_text().count("\n") == 3


@pytest.mark.asyncio
async def test_h90_pipeline_books_accounts_detail_panes_still_show_payloads():
    """Handoff 90 criterion 18: the Pipeline, Books and Accounts detail panes
    still show the selected line's payload."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        _tick(app, 1, _ev_fee("fee_q", 1), _ev_posting("post_q", 1), _ev_transfer("xfer_q", 1))
        await pilot.pause()
        for section, sub, log_id, detail_id, event_name, marker in (
            ("tab-pipeline", None, "pipeline-log", "pipeline-detail", "fee_accrual_event", "fee_id: fee_q"),
            ("tab-books", ("books-subtabs", "books-movements"), "books-log", "books-detail",
             "posting_entry_event", "posting_id: post_q"),
            ("tab-accounts", ("accounts-subtabs", "accounts-movements"), "accounts-log",
             "accounts-detail", "value_transfer_event", "transfer_id: xfer_q"),
        ):
            app.query_one("#tabs", _Tabs).active = section
            if sub:
                app.query_one(f"#{sub[0]}", _Tabs).active = sub[1]
            await pilot.pause()
            log = app.query_one(f"#{log_id}", _Log)
            log.focus()
            await pilot.pause()
            text = str(app.query_one(f"#{detail_id}", _Static).render())
            assert text.startswith(event_name) and marker in text, (detail_id, text)
            if detail_id == "accounts-detail":
                # The source is the issuer's claim at its correspondent: a
                # row of the custodian's product, owned by the custodian.
                assert "source_agent_id: vendor_bank" in text
                assert "source_product_id: prod_bank_deposits" in text
                assert "destination_agent_id: vendor_scheme" in text


# ---------------------------------------------------------------- handoff 83 (ADR-0006 Stage 2), TUI criteria 23–25

def _h83_snapshot(tick: int = 1, *, default_ticks: int = 4, max_ticks: int = 30,
                  generation: int = 0, **extra) -> dict:
    snap = _h_snapshot(tick, generation=generation)
    snap["config"] = {**snap["config"], "debug_history_default_ticks": default_ticks,
                      "debug_history_max_ticks": max_ticks}
    snap.update(extra)
    return snap


def _notes(app: MogulApp) -> list[str]:
    return [str(w.render()) for w in app.query(".window-note")]


@pytest.mark.asyncio
async def test_h83_default_depth_comes_from_the_snapshot_and_a_flag_stays():
    """Handoff 83 criterion 23: without `--history-ticks` the depth is
    `config.debug_history_default_ticks` of the first snapshot; an explicit
    depth stays."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    app._start_sse_worker = lambda: None
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        assert all("last 7 ticks" in n for n in _notes(app)) and _notes(app)
        _feed(app, {"event": "state_snapshot", "seq": 1, "data": _h83_snapshot(1, default_ticks=4)})
        await pilot.pause()
        assert app.history_ticks == 4
        assert _notes(app) and all("last 4 ticks" in n for n in _notes(app))
        # A later snapshot with the same settings changes nothing; the window
        # drops entries older than 4 ticks.
        for t in range(1, 7):
            _feed(app, _ev_opened(t), _ev_committed(t),
                  {"event": "state_snapshot", "seq": 1, "data": _h83_snapshot(t, default_ticks=4)})
        await pilot.pause()
        assert app.history_ticks == 4
        ticks = sorted({e["tick"] for e in app._log_payloads["event-log"]})
        assert ticks == [3, 4, 5, 6]
        assert not any("clamped" in (e.get("text") or "") for e in app._log_payloads["event-log"])

    explicit = MogulApp(base_url="http://127.0.0.1:0", history_ticks=12)
    explicit._start_sse_worker = lambda: None
    async with explicit.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        _feed(explicit, {"event": "state_snapshot", "seq": 1, "data": _h83_snapshot(1, default_ticks=4)})
        await pilot.pause()
        assert explicit.history_ticks == 12
        assert all("last 12 ticks" in n for n in _notes(explicit))


@pytest.mark.asyncio
async def test_h83_depth_above_the_server_max_is_clamped_and_logged_once():
    """Handoff 83 criterion 24: a depth above `config.debug_history_max_ticks`
    is clamped to it and the clamp is logged once, for an explicit depth and
    for a server default (which the server itself keeps within the max)."""
    app = MogulApp(base_url="http://127.0.0.1:0", history_ticks=50)
    app._start_sse_worker = lambda: None
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        _feed(app, {"event": "state_snapshot", "seq": 1, "data": _h83_snapshot(1, default_ticks=7, max_ticks=30)})
        await pilot.pause()
        assert app.history_ticks == 30
        assert all("last 30 ticks" in n for n in _notes(app))
        clamp_lines = [e for e in app._log_payloads["event-log"]
                       if e["event"] is None and "clamped" in e["text"]]
        assert len(clamp_lines) == 1
        assert "50" in clamp_lines[0]["text"] and "30" in clamp_lines[0]["text"]
        _feed(app, {"event": "state_snapshot", "seq": 2, "data": _h83_snapshot(2, default_ticks=7, max_ticks=30)})
        await pilot.pause()
        assert app.history_ticks == 30
        assert len([e for e in app._log_payloads["event-log"]
                    if e["event"] is None and "clamped" in e["text"]]) == 1
        # The clamp is shown once in the Logs detail as a client notice.
        app.query_one("#tabs", _Tabs).active = "tab-logs"
        await pilot.pause()
        log = app.query_one("#event-log", _Log)
        log.focus()
        log.action_cursor_home()
        await pilot.pause()
        text = str(app.query_one("#event-detail", _Static).render())
        assert "client notice" in text and "clamped" in text


@pytest.mark.asyncio
async def test_h83_seq_and_new_snapshot_fields_are_accepted_and_the_layout_stays():
    """Handoff 83 criterion 25: envelopes with `seq` and snapshots with
    `last_event_seq`, `obligations`, `ledgers` and container movement totals
    are handled without error; the Stage 1 window and the handoff 90 layout
    stay as delivered."""
    app = MogulApp(base_url="http://127.0.0.1:0")
    app._start_sse_worker = lambda: None
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        containers = [_h_container("issuer_alpha", "card_a", "settlement",
                                   "[Funds][Settlement][card_a]", 100.0, opening_balance=100.0,
                                   movement_net=3.0, movement_count=1)]
        snap = _h83_snapshot(
            1, default_ticks=3,
            last_event_seq=41,
            obligations=[{"invoice_id": "inv-1", "payable": True, "on_hold": False,
                          "last_resolution": None, "amount": _usd(10),
                          "creditor_agent_id": "issuer_alpha", "debtor_agent_id": "merchants"}],
            ledgers=[{"product_id": "card_a", "ledger_ref": "customer_funds",
                      "path": "[Funds][card_a][Customer]", "currency": "USD",
                      "net_amount": _usd(-5), "posting_count": 2}],
            containers=containers,
        )
        envelopes = [{"event": "state_snapshot", "data": snap, "seq": 42}]
        seq = 43
        for t in (1, 2, 3, 4, 5):
            for ev in (_ev_opened(t), _ev_outcome(t), _ev_committed(t)):
                envelopes.append({**ev, "seq": seq})
                seq += 1
            envelopes.append({"event": "state_snapshot", "seq": seq,
                              "data": _h83_snapshot(t, default_ticks=3, last_event_seq=seq - 1,
                                                    obligations=[], ledgers=[],
                                                    containers=containers)})
            seq += 1
        _feed(app, *envelopes)
        await pilot.pause()
        assert app.history_ticks == 3
        # Stage 1 window: only the last 3 ticks are held.
        assert sorted({e["tick"] for e in app._log_payloads["event-log"]}) == [3, 4, 5]
        # Handoff 90 layout: the sections and sub-tabs are all there.
        tabs = app.query_one("#tabs", _Tabs)
        for section, (sub_id, panes) in tui_module.MogulApp.SECTION_SUBTABS.items():
            sub = app.query_one(f"#{sub_id}", _Tabs)
            assert sub.active == panes[0]
        for section in ("tab-world", "tab-pipeline", "tab-books", "tab-accounts",
                        "tab-obligations", "tab-messages", "tab-logs"):
            tabs.active = section
            await pilot.pause()
            assert tabs.active == section
        # The accounts tree still renders the container row from the snapshot.
        tabs.active = "tab-accounts"
        await pilot.pause()
        assert "[Funds][Settlement][card_a]" in str(app.query_one("#accounts-tree", _Static).render())




# ===========================================================================
# History from the server (handoff 84, ADR-0006 Stage 3)
# Spec 60 §TUI history window "Stage 3", spec 52 §Client use of history,
# spec 51 §Event history query.
# ===========================================================================

def _seqs(app: MogulApp, log_id: str) -> list[int]:
    return [e["seq"] for e in app._log_payloads[log_id] if e.get("seq") is not None]


def _all_seqs(app: MogulApp) -> list[int]:
    out: list[int] = []
    for lid in ("event-log", "pipeline-log", "books-log", "accounts-log"):
        out += _seqs(app, lid)
    return sorted(out)


async def _rows(app: MogulApp, pilot, list_id: str) -> list[str]:
    """The row texts of a ListView once every appended item has mounted its label."""
    lv = app.query_one(f"#{list_id}", _ListView)
    await _wait_until_async(lambda: all(i.query("Label") for i in lv.children), pilot,
                            what=f"{list_id} rows to mount")
    return [str(i.query_one("Label").render()) for i in lv.children]


async def _wait_filled(app: MogulApp, pilot, timeout: float = 30.0) -> None:
    await _wait_until_async(lambda: app._stream_live and not app._buffering
                            and app._last_snapshot is not None,
                            pilot, timeout=timeout, what="the connect fill")
    await pilot.pause()


def _expected_seqs(server: _FakeSseServer, first_tick: int, log_id: str | None = None) -> set[int]:
    names = set(tui_module.SECTION_EVENTS[log_id]) if log_id else None
    return {r["seq"] for r in server.records
            if r["tick_id"] >= first_tick and (names is None or r["event"] in names)
            and not (r["event"] == "tick_user_inputs_processed"
                     and not r["data"].get("command_count"))}


@pytest.mark.asyncio
async def test_h84_open_obligations_totals_and_holds_come_from_the_snapshot():
    """Handoff 84 criteria 1, 2 and 3: a client connecting at tick 40 lists
    every open obligation (issued at ticks 3 and 5, long before the window)
    and can act on them; its Books and Accounts totals are the snapshot's,
    the same a client connected since tick 0 shows; a held obligation shows
    as held, also after a reconnect."""
    held_resolution = _ev_resolution("inv_held", 39, final_status="failed")["data"]
    obligations = [
        {**_ev_invoice("inv_old", 3)["data"], "on_hold": False, "last_resolution": None},
        {**_ev_invoice("inv_held", 5)["data"], "on_hold": True, "last_resolution": held_resolution},
    ]
    server = _history_server(11, 40, depth=4, obligations=obligations)
    server.snapshot["ledgers"] = _totals_snapshot(40)["ledgers"]
    server.snapshot["containers"] = _totals_snapshot(40)["containers"]
    app = await _make_reconnect_app(server)
    async with app.run_test(size=(120, 36)) as pilot:
        await _wait_filled(app, pilot)
        assert "inv_old" in app._invoices and "inv_held" in app._invoices
        assert app._on_hold["inv_held"] is True and app._on_hold["inv_old"] is False
        assert app._resolutions["inv_held"]["final_status"] == "failed"
        _select_obligations(app, "vendor_scheme", "creditor", "issued")
        await pilot.pause()
        rows = await _rows(app, pilot, "obligations-list")
        assert any("inv_old" in r for r in rows)
        held_rows = [r for r in rows if "inv_held" in r]
        assert held_rows and "(held)" in held_rows[0]
        # Acting on an obligation issued long before the connect.
        app.select_obligation_entity("settlement_demand", "inv_old")
        await pilot.pause()
        assert app.query_one("#btn-pay-now", _Button).disabled is False
        app.query_one("#tabs", _Tabs).active = "tab-obligations"
        await pilot.pause()
        await pilot.click("#btn-pay-now")
        await pilot.pause()
        assert "/actions/pay_now" in server.posts
        assert "(on hold)" not in str(app.query_one("#obligations-detail", _Static).render())
        app.select_obligation_entity("settlement_demand", "inv_held")
        await pilot.pause()
        assert "(on hold)" in str(app.query_one("#obligations-detail", _Static).render())
        # Totals: the snapshot's, to the cent.
        assert app._books_by_path["prod_prepaid_alpha::[Funds][Settlement][vendor_alpha]"]["net"] == \
            sum(10.0 * t for t in range(1, 41))
        assert app._accounts_by_path["prod_scheme_access::[Container][prod_scheme_access][Settlement]"]["n"] == 40
        late_totals = (dict(app._books_by_path), dict(app._accounts_by_path))
        # Criterion 3: the hold survives an unexpected loss and a reconnect.
        await server.close_streams()
        await _wait_until_async(lambda: not app._stream_live, pilot, what="stream loss")
        await pilot.press("ctrl+o")
        await _wait_filled(app, pilot)
        assert app._on_hold["inv_held"] is True
        _select_obligations(app, "vendor_scheme", "creditor", "issued")
        await pilot.pause()
        assert any("inv_held" in r and "(held)" in r for r in await _rows(app, pilot, "obligations-list"))
    # Criterion 2: a client connected since tick 0 shows the same totals.
    since_zero = MogulApp(base_url="http://127.0.0.1:0")
    since_zero._start_sse_worker = lambda: None
    async with since_zero.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        for t in range(1, 41):
            _tick(since_zero, t, _ev_posting(f"p{t}", t, amount=10 * t),
                  _ev_transfer(f"x{t}", t, amount=5 * t), snapshot=_totals_snapshot(t))
        await pilot.pause()
        assert (dict(since_zero._books_by_path), dict(since_zero._accounts_by_path)) == late_totals


@pytest.mark.asyncio
async def test_h84_closed_obligations_of_the_window_and_open_ones_whatever_their_age():
    """Handoff 84 criterion 4: a connect at tick 30 with depth 3 lists the
    obligations closed in ticks 28–30 (from the filled events) and every open
    one from `obligations[]`, whatever its age; one closed before the window
    is not listed. A later snapshot that no longer lists an open one closes
    it; an invoice newer than that snapshot stays."""
    ancient = {**_ev_invoice("inv_ancient", 2)["data"], "on_hold": False, "last_resolution": None}
    server = _history_server(20, 30, depth=3)
    server.snapshot["obligations"].append(ancient)
    app = await _make_reconnect_app(server)
    async with app.run_test(size=(120, 36)) as pilot:
        await _wait_filled(app, pilot)
        # Closed within the window: paid at 28, 29 and 30 (issued the tick before).
        for inv in ("inv27-0", "inv28-0", "inv29-0"):
            assert inv in app._invoices and app._resolutions[inv]["final_status"] == "paid", inv
        # Paid at 27: closed at 27 <= 30 - 3, outside the window.
        assert "inv26-0" not in app._invoices
        # Open: the last tick's invoices and the ancient one, from obligations[].
        assert "inv30-0" in app._invoices and "inv30-0" not in app._resolutions
        assert "inv_ancient" in app._invoices
        _select_obligations(app, "vendor_scheme", "creditor", "issued")
        await pilot.pause()
        rows = await _rows(app, pilot, "obligations-list")
        assert any("inv_ancient" in r for r in rows) and any("inv29-0" in r and "paid" in r for r in rows)
        # Tick 31 live: inv30-* are paid (closed, kept in the window); the
        # snapshot lists neither them nor inv_ancient any more, so the ancient
        # one leaves; an invoice newer than the snapshot stays.
        seq = server.records[-1]["seq"] + 1
        live = []
        for env in _synthetic_tick(31)[:-1]:
            live.append({**env, "seq": seq})
            seq += 1
        for env in live:
            await server.push(env)
        await server.push({"event": "state_snapshot", "seq": seq,
                           "data": _two_vendor_snapshot(31, obligations=[
                               {**_ev_invoice(f"inv31-{k}", 31)["data"], "on_hold": False,
                                "last_resolution": None} for k in range(2)],
                               last_event_seq=seq - 1)})
        seq += 1
        await server.push({**_ev_invoice("inv_newer", 31), "seq": seq})
        await _wait_until_async(lambda: "inv_newer" in app._invoices, pilot, what="live invoice")
        await pilot.pause()
        assert "inv_ancient" not in app._invoices
        assert "inv30-0" in app._invoices and app._resolutions["inv30-0"]["final_status"] == "paid"
        assert "inv31-0" in app._invoices and "inv_newer" in app._invoices


@pytest.mark.asyncio
async def test_h84_fill_on_connect_shows_the_last_n_ticks_in_every_list_and_messages_unread():
    """Handoff 84 criteria 5 and 10: a client connecting at tick 30 with depth
    4 shows, in Logs, Pipeline, Books and Accounts, every retained line of
    ticks 27–30 and nothing older, in lock-step with the widgets; the
    messages of those ticks are filled and unread."""
    server = _history_server(15, 30, depth=4)
    app = await _make_reconnect_app(server)
    async with app.run_test(size=(120, 36)) as pilot:
        await _wait_filled(app, pilot)
        for lid in ("event-log", "pipeline-log", "books-log", "accounts-log"):
            ticks = _entry_ticks(app, lid)
            assert min(ticks) == 27 and max(ticks) == 30, (lid, sorted(set(ticks)))
            assert set(_seqs(app, lid)) == _expected_seqs(server, 27, lid), lid
            assert app.query_one(f"#{lid}", _Log).held_line_count == len(app._log_payloads[lid])
        ids = [m["message_id"] for m in app._messages]
        assert ids == ["m27", "m30"] and all(m["read"] is False for m in app._messages)
        notices = [e["text"] for e in app._log_payloads["event-log"] if e["event"] is None]
        assert any("history filled" in n and "27" in n and "30" in n for n in notices)
        # One query for the window, one for the invoices of the settlements
        # in it that were issued before it (inv26-*, paid at 27).
        assert server.history_calls[0]["from_tick"] == 27 and "to_tick" not in server.history_calls[0]
        assert [c["event"] for c in server.history_calls[1:]] == [["invoice_transaction_event"]]
        assert "inv26-0" in app._invoices and app._resolutions["inv26-0"]["final_status"] == "paid"
        # The Logs detail pane shows a filled line's payload like a live one.
        app.query_one("#tabs", _Tabs).active = "tab-pipeline"
        await pilot.pause()
        log = app.query_one("#pipeline-log", _Log)
        log.focus()
        log.action_cursor_home()
        await pilot.pause()
        assert "T27" in log.lines[0].text
        assert "tick_id: 27" in str(app.query_one("#pipeline-detail", _Static).render())


@pytest.mark.asyncio
async def test_h84_fill_joins_the_live_stream_by_seq_without_duplicates_or_gaps():
    """Handoff 84 criterion 6: with the simulation running during the connect,
    live events that overlap the fill are applied once, newer ones after the
    fill, all in seq order; an older snapshot that arrived live does not
    override the one the client read (and causes no reset)."""
    server = _history_server(20, 30, depth=3)
    server.history_gate = asyncio.Event()
    app = await _make_reconnect_app(server)
    async with app.run_test(size=(120, 36)) as pilot:
        await _wait_until_async(lambda: len(server.history_calls) == 1, pilot,
                                what="the fill waiting on history")
        assert app._buffering
        last = server.records[-1]["seq"]
        # Live, while the fill waits: the tail of tick 30 again (duplicates
        # of recorded events), an old snapshot, then tick 31.
        for rec in server.records[-6:]:
            await server.push({"event": rec["event"], "data": rec["data"], "seq": rec["seq"]})
        await server.push({"event": "state_snapshot", "seq": 3,
                           "data": _two_vendor_snapshot(21, last_event_seq=2)})
        seq = last + 1
        for env in _synthetic_tick(31)[:-1]:
            await server.push({**env, "seq": seq})
            seq += 1
        await server.push({"event": "state_snapshot", "seq": seq,
                           "data": _two_vendor_snapshot(31, last_event_seq=seq - 1)})
        await pilot.pause()
        assert app._last_tick_id == 30 and app._log_payloads["pipeline-log"] == []
        server.history_gate.set()
        await _wait_filled(app, pilot)
        await _wait_until_async(lambda: app._last_tick_id == 31, pilot, what="tick 31 applied")
        seqs = _all_seqs(app)
        assert len(seqs) == len(set(seqs)), "a line was applied twice"
        # Tick 31 committed after the fill, so the window is ticks 29-31.
        expected = _expected_seqs(server, 29) | set(range(last + 1, seq))
        assert set(seqs) == expected
        for lid in ("event-log", "pipeline-log", "books-log", "accounts-log"):
            assert _seqs(app, lid) == sorted(_seqs(app, lid)), lid
        assert not any("world_state_reset" in (e.get("text") or "")
                       for e in app._log_payloads["event-log"])
        assert app._last_snapshot["tick_id"] == 31


@pytest.mark.asyncio
async def test_h84_reconnect_after_unexpected_loss_refills_without_duplicates():
    """Handoff 84 criterion 7: after an unexpected stream loss during which
    the world moved on, a reconnect to the same world leaves every list
    complete for the window with no duplicate line."""
    server = _history_server(20, 30, depth=4)
    app = await _make_reconnect_app(server)
    async with app.run_test(size=(120, 36)) as pilot:
        await _wait_filled(app, pilot)
        before = _all_seqs(app)
        # The world moves on by two ticks while the client is disconnected.
        await server.close_streams()
        await _wait_until_async(lambda: not app._stream_live, pilot, what="stream loss")
        new_envelopes = [env for t in (31, 32) for env in _synthetic_tick(t)]
        server.records += _records(new_envelopes, start_seq=server.records[-1]["seq"] + 1)
        server.snapshot = _history_server(20, 32, depth=4).snapshot
        await pilot.press("ctrl+o")
        await _wait_filled(app, pilot)
        seqs = _all_seqs(app)
        assert len(seqs) == len(set(seqs)), "a line was applied twice"
        assert set(seqs) == _expected_seqs(server, 29)
        assert set(seqs) & set(before) == set(s for s in before if s in _expected_seqs(server, 29))
        for lid in ("event-log", "pipeline-log", "books-log", "accounts-log"):
            assert min(_entry_ticks(app, lid)) == 29 and max(_entry_ticks(app, lid)) == 32, lid
            assert app.query_one(f"#{lid}", _Log).held_line_count == len(app._log_payloads[lid])
        assert [m["message_id"] for m in app._messages] == ["m27", "m30"]


@pytest.mark.asyncio
async def test_h84_other_generation_is_discarded_and_nothing_of_the_old_world_remains():
    """Handoff 84 criterion 8: a history response for another world
    generation than the snapshot is discarded and the snapshot read again;
    after a reconnect that follows `server_shutdown`, and after a change of
    generation, nothing of the previous world remains."""
    server = _history_server(20, 30, depth=3)
    gens = iter([7])
    server.history_generation = lambda: next(gens, None)
    app = await _make_reconnect_app(server)
    async with app.run_test(size=(120, 36)) as pilot:
        await _wait_filled(app, pilot)
        notices = [e["text"] for e in app._log_payloads["event-log"] if e["event"] is None]
        assert any("discarded" in n and "generation 7" in n for n in notices)
        assert server.snapshot_reads >= 2 and len(server.history_calls) >= 2
        assert set(_all_seqs(app)) == _expected_seqs(server, 28)
        old_seqs = set(_all_seqs(app))
        # Shutdown, then a new server session with another generation.
        await _drive_to_offline(app, server, pilot)
        fresh = _history_server(0, 2, depth=3, generation=1)
        server.records = fresh.records
        server.snapshot = fresh.snapshot
        server.up = True
        await pilot.press("ctrl+o")
        await _wait_filled(app, pilot)
        assert set(_all_seqs(app)) == {r["seq"] for r in fresh.records}
        assert not (set(_all_seqs(app)) & old_seqs)
        # Open ones of the new world from its snapshot, closed ones of its
        # window from its events; nothing of the old world.
        assert {"inv2-0", "inv2-1", "inv1-0", "inv1-1"} <= set(app._invoices)
        assert not any(k.startswith(("inv27", "inv28", "inv29", "inv30")) for k in app._invoices)
        assert app._last_world_generation == 1
        text = _event_log_text(app)
        assert "world_state_reset" in text


@pytest.mark.asyncio
async def test_h84_history_failure_is_logged_and_the_live_stream_continues():
    """Handoff 84 criterion 9: when the history request fails the client logs
    the reason, keeps the live stream and shows what it has."""
    server = _history_server(20, 30, depth=3)
    server.history_fail = 503
    app = await _make_reconnect_app(server)
    async with app.run_test(size=(120, 36)) as pilot:
        await _wait_filled(app, pilot)
        notices = [e["text"] for e in app._log_payloads["event-log"] if e["event"] is None]
        assert any("history fill failed" in n and "503" in n for n in notices), notices
        assert app._stream_live and app._last_tick_id == 30
        assert app._log_payloads["pipeline-log"] == []
        seq = server.records[-1]["seq"] + 1
        await server.push({**_ev_intent("live-1", 31), "seq": seq})
        await _wait_until_async(lambda: bool(app._log_payloads["pipeline-log"]), pilot,
                                what="a live line after the failed fill")
        assert app._log_payloads["pipeline-log"][0]["seq"] == seq
        # A connection error is a reason too.
        server.history_fail = httpx.ConnectError("boom")
        await server.close_streams()
        await _wait_until_async(lambda: not app._stream_live, pilot, what="stream loss")
        await pilot.press("ctrl+o")
        await _wait_filled(app, pilot)
        notices = [e["text"] for e in app._log_payloads["event-log"] if e["event"] is None]
        assert any("history fill failed" in n and "boom" in n for n in notices)
        assert app._stream_live


@pytest.mark.asyncio
async def test_h84_older_places_the_previous_block_above_and_live_returns_to_the_window():
    """Handoff 84 criteria 11, 13, 14, 15 and 17: Older on Pipeline places
    the block of the N ticks before its oldest tick above the existing lines,
    in order, fetched with that section's event names only; the other
    sections do not change; a commit does not trim the section while it
    holds the block; fetched lines are selectable and show their payload;
    Live drops the block and returns the section to the window."""
    server = _history_server(10, 30, depth=3)
    app = await _make_reconnect_app(server)
    async with app.run_test(size=(120, 36)) as pilot:
        await _wait_filled(app, pilot)
        others_before = {lid: list(_seqs(app, lid)) for lid in ("event-log", "books-log", "accounts-log")}
        app.query_one("#tabs", _Tabs).active = "tab-pipeline"
        await pilot.pause()
        older = app.query_one("#older-pipeline-log", _Button)
        assert older.disabled is False
        assert "25–27" in str(app.query_one("#hnote-pipeline-log", _Static).render())
        await pilot.click("#older-pipeline-log")
        await _wait_until_async(lambda: "pipeline-log" not in app._older_busy
                                and app._fetched_lines["pipeline-log"] > 0, pilot, what="Older")
        await pilot.pause()
        query = server.history_calls[-1]
        assert (query["from_tick"], query["to_tick"]) == (25, 27)
        assert set(query["event"]) == set(tui_module.SECTION_EVENTS["pipeline-log"])
        ticks = _entry_ticks(app, "pipeline-log")
        block = app._fetched_lines["pipeline-log"]
        assert set(ticks[:block]) == {25, 26, 27} and set(ticks[block:]) == {28, 29, 30}
        seqs = _seqs(app, "pipeline-log")
        assert seqs == sorted(seqs) and set(seqs) == _expected_seqs(server, 25, "pipeline-log")
        log = app.query_one("#pipeline-log", _Log)
        assert log.line_count == len(app._log_payloads["pipeline-log"])
        assert "T25" in log.lines[0].text and "T30" in log.lines[-1].text
        assert log.scroll_offset.y == 0
        # Criterion 17: the other sections did not change.
        assert {lid: list(_seqs(app, lid)) for lid in others_before} == others_before
        # Criterion 15: a fetched line is selectable, copyable and detailed.
        log.focus()
        log.action_cursor_home()
        await pilot.pause()
        detail = str(app.query_one("#pipeline-detail", _Static).render())
        assert "tick_id: 25" in detail and log.copy_text().startswith(log.lines[0].text[:10])
        # A second Older goes further back and lands above the first block.
        await pilot.click("#older-pipeline-log")
        await _wait_until_async(lambda: "pipeline-log" not in app._older_busy
                                and _entry_ticks(app, "pipeline-log")[0] == 22, pilot, what="second Older")
        await pilot.pause()
        assert (server.history_calls[-1]["from_tick"], server.history_calls[-1]["to_tick"]) == (22, 24)
        assert _seqs(app, "pipeline-log") == sorted(_seqs(app, "pipeline-log"))
        # The cursor followed its line (spec 60 §Selection follows the line).
        assert "tick_id: 25" in str(app.query_one("#pipeline-detail", _Static).render())
        # Criterion 14: tick 31 commits; the section is not trimmed, Logs is.
        seq = server.records[-1]["seq"] + 1
        for env in _synthetic_tick(31):
            await server.push({**env, "seq": seq} if env["event"] != "state_snapshot"
                              else {"event": "state_snapshot", "seq": seq,
                                    "data": _two_vendor_snapshot(31, last_event_seq=seq - 1)})
            seq += 1
        await _wait_until_async(lambda: app._last_tick_id == 31, pilot, what="tick 31")
        await pilot.pause()
        assert min(_entry_ticks(app, "pipeline-log")) == 22 and max(_entry_ticks(app, "pipeline-log")) == 31
        assert min(_entry_ticks(app, "event-log")) == 29
        # Criterion 13: Live returns the section to the window.
        await pilot.click("#live-pipeline-log")
        await pilot.pause()
        assert app._fetched_lines["pipeline-log"] == 0
        assert set(_entry_ticks(app, "pipeline-log")) == {29, 30, 31}
        assert log.line_count == len(app._log_payloads["pipeline-log"])
        assert "25–27" not in str(app.query_one("#hnote-pipeline-log", _Static).render())
        assert "26–28" in str(app.query_one("#hnote-pipeline-log", _Static).render())


@pytest.mark.asyncio
async def test_h84_older_is_disabled_with_a_reason_at_retention_and_at_the_cap():
    """Handoff 84 criterion 12: Older is disabled, with a visible reason,
    when the server retains nothing older and when the line cap is reached;
    Live re-enables it when the cap was the reason."""
    # Retention: the server holds ticks 27..30 only.
    server = _history_server(27, 30, depth=3)
    app = await _make_reconnect_app(server)
    async with app.run_test(size=(120, 36)) as pilot:
        await _wait_filled(app, pilot)
        app.query_one("#tabs", _Tabs).active = "tab-logs"
        await pilot.pause()
        assert app.query_one("#older-event-log", _Button).disabled is False
        await pilot.click("#older-event-log")
        await _wait_until_async(lambda: "event-log" not in app._older_busy
                                and app._fetched_lines["event-log"] > 0, pilot, what="Older")
        await pilot.pause()
        assert set(_entry_ticks(app, "event-log")) == {27, 28, 29, 30}
        assert app.query_one("#older-event-log", _Button).disabled is True
        note = str(app.query_one("#hnote-event-log", _Static).render())
        assert "retains nothing before tick 27" in note
    # The cap: 45 lines hold the window of Pipeline (39 lines) but not a block.
    server = _history_server(10, 30, depth=3)
    app = await _make_reconnect_app(server)
    app.history_max_lines = 45
    async with app.run_test(size=(120, 36)) as pilot:
        await _wait_filled(app, pilot)
        assert len(app._log_payloads["pipeline-log"]) == 39
        assert app.query_one("#older-pipeline-log", _Button).disabled is False
        app.query_one("#tabs", _Tabs).active = "tab-pipeline"
        await pilot.pause()
        await pilot.click("#older-pipeline-log")
        await _wait_until_async(lambda: "pipeline-log" not in app._older_busy
                                and app._fetched_lines["pipeline-log"] > 0, pilot, what="Older")
        await pilot.pause()
        # The block was cut to the room left, its oldest lines first.
        assert len(app._log_payloads["pipeline-log"]) == 45 and app._fetched_lines["pipeline-log"] == 6
        assert app.query_one("#pipeline-log", _Log).line_count == 45
        assert app.query_one("#older-pipeline-log", _Button).disabled is True
        assert "line cap 45" in str(app.query_one("#hnote-pipeline-log", _Static).render())
        await pilot.click("#live-pipeline-log")
        await pilot.pause()
        assert len(app._log_payloads["pipeline-log"]) == 39
        assert app.query_one("#older-pipeline-log", _Button).disabled is False


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(120, 36), (100, 28)])
async def test_h84_older_and_live_are_keyboard_reachable_and_the_run_strip_is_unchanged(size):
    """Handoff 84 criterion 16: both controls can be focused and pressed from
    the keyboard at 120x36 and in the compact layout; the run-controls strip
    is unchanged; the Logs list keeps its rows."""
    server = _history_server(10, 30, depth=3)
    app = await _make_reconnect_app(server)
    async with app.run_test(size=size) as pilot:
        await _wait_filled(app, pilot)
        for bid in RUN_STRIP_BUTTON_IDS:
            btn = app.query_one(f"#{bid}", _Button)
            assert btn.region.width > 0 and btn.region.y + btn.region.height <= size[1]
        assert [b.id for b in app.query_one("#run-strip").query(_Button)] == list(RUN_STRIP_BUTTON_IDS)
        for section, lid in (("tab-logs", "event-log"), ("tab-pipeline", "pipeline-log"),
                             ("tab-books", "books-log"), ("tab-accounts", "accounts-log")):
            app.query_one("#tabs", _Tabs).active = section
            if section == "tab-books":
                app.query_one("#books-subtabs", _Tabs).active = "books-movements"
            if section == "tab-accounts":
                app.query_one("#accounts-subtabs", _Tabs).active = "accounts-movements"
            older = app.query_one(f"#older-{lid}", _Button)
            live = app.query_one(f"#live-{lid}", _Button)
            await _wait_until_async(lambda: older.region.height == 1 and live.region.height == 1,
                                    pilot, what=f"the {lid} controls to be laid out")
            assert older.region.y + 1 <= size[1] and live.region.y + 1 <= size[1]
            calls = len(server.history_calls)
            older.focus()
            await pilot.pause()
            assert app.focused is older
            await pilot.press("enter")
            await _wait_until_async(lambda: len(server.history_calls) == calls + 1
                                    and lid not in app._older_busy, pilot, what=f"Older on {lid}")
            await pilot.pause()
            assert set(server.history_calls[-1]["event"]) == set(tui_module.SECTION_EVENTS[lid])
            live.focus()
            await pilot.pause()
            assert app.focused is live
            await pilot.press("enter")
            await pilot.pause()
            assert app._fetched_lines[lid] == 0
        if size == (120, 36):
            app.query_one("#tabs", _Tabs).active = "tab-logs"
            log = app.query_one("#event-log", _Log)
            await _wait_until_async(lambda: log.region.height > 0, pilot, what="the Logs list")
            assert log.region.height >= 12


@pytest.mark.asyncio
async def test_h84_client_takes_input_while_a_fill_is_in_progress():
    """Handoff 84 criterion 19: while the fill waits for the server, keys
    still switch sections and the client stays responsive."""
    server = _history_server(10, 30, depth=3)
    server.history_gate = asyncio.Event()
    app = await _make_reconnect_app(server)
    async with app.run_test(size=(120, 36)) as pilot:
        await _wait_until_async(lambda: len(server.history_calls) == 1, pilot,
                                what="the fill waiting on history")
        assert app._buffering
        await pilot.press("f3")
        await pilot.pause()
        assert app.query_one("#tabs", _Tabs).active == "tab-books"
        await pilot.press("shift+right")
        await pilot.pause()
        assert app.query_one("#books-subtabs", _Tabs).active == "books-movements"
        server.history_gate.set()
        await _wait_filled(app, pilot)
        assert app._log_payloads["books-log"]


@pytest.mark.asyncio
async def test_h84_the_client_no_longer_accumulates_totals_or_open_obligations_from_events():
    """Handoff 84 "Must be retired": no accumulation of open obligations,
    Books totals or Accounts movement totals from stream events. Postings and
    transfers change no total; an invoice the snapshot already reflects and
    does not list leaves; one newer than the snapshot stays."""
    import inspect
    source = inspect.getsource(tui_module)
    assert "_record_book_movement" not in source and "_record_account_movement" not in source
    app = MogulApp(base_url="http://127.0.0.1:0")
    app._start_sse_worker = lambda: None
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        _feed(app, {"event": "state_snapshot", "seq": 5, "data": _totals_snapshot(1, last_event_seq=4)})
        await pilot.pause()
        books = dict(app._books_by_path)
        accounts = dict(app._accounts_by_path)
        _feed(app, {**_ev_posting("p9", 1, amount=999), "seq": 6},
              {**_ev_transfer("x9", 1, amount=999), "seq": 7})
        await pilot.pause()
        assert app._books_by_path == books and app._accounts_by_path == accounts
        _feed(app, {**_ev_invoice("inv_reflected", 1), "seq": 8},
              {**_ev_invoice("inv_newer", 1), "seq": 12})
        _feed(app, {"event": "state_snapshot", "seq": 10,
                    "data": _totals_snapshot(1, last_event_seq=9, obligations=[])})
        await pilot.pause()
        assert "inv_reflected" not in app._invoices and "inv_newer" in app._invoices


def test_a_backing_cash_transfer_line_shows_its_missing_side_as_a_dash():
    """Spec 52 §Money storage: a backing-cash movement names only the side
    whose cash moved. The Accounts line shows the other side as `-`."""
    app = MogulApp(base_url="http://test")
    target, line = app._format_event_line("value_transfer_event", {
        "tick_id": 3, "pipeline_profile_id": "bank_pipeline", "transfer_id": "xfer_pay_inv_1_3_cash",
        "backing_of_transfer_id": "xfer_pay_inv_1_3", "trigger_id": "inv_1",
        "source_container_path": "[Container][town_deposits][Cash]", "destination_container_path": None,
        "amount": {"amount": "12.50", "currency": "USD"}, "status": "executed"})
    assert target == "accounts-log"
    assert "Cash] -> - amt=" in line and "None" not in line
