"""Textual TUI client for Payments Mogul prototype_vendor_pop_v1.

Usage:
    python -m client.tui [--url http://localhost:8000]
                         [--history-ticks N] [--history-max-lines N]

    --history-ticks N       depth of the history window in ticks (integer >= 1;
                            default: the server's debug_history_default_ticks
                            from the snapshot; a depth above its
                            debug_history_max_ticks is clamped, and the clamp
                            is logged once). When tick T commits, every
                            windowed entry of a tick <= T - N is dropped
                            (ADR-0006).
    --history-max-lines N   line cap per list (integer >= 1, default 2000).
                            When the cap is reached the oldest lines go first,
                            even inside the window.

Implements the client-side of 51-api-contract and 52-realtime-ui-protocol:
- pause-pending UI state until the current tick commits; pause_cancelled clears it
- world_restarting/world_restarted lifecycle banner
- server_shutdown notice with reconnect hint
- expected vs unexpected stream-close handling
- Exit (spec 12 §Exit client / 60 §Text client exit): labeled run-strip button
  + shown ctrl+q shortcut; client-local, never calls reload/shutdown
- Reconnect (spec 52 §Manual reconnect / 60 §Text client reconnect): banner-row
  button + ctrl+o; re-opens /events and re-reads /snapshot, sends no command
- History window (spec 60 §TUI history window, ADR-0006 Stage 1, handoff 82):
  bounded lists, open obligations and unread messages exempt, literal payload
  text, once-per-tick refresh of the summary blocks and lists
- Section layout (spec 60 §Section layout / §Selected-row detail, handoff 90):
  World, Books and Accounts sub-tabs with snapshot-built scope selectors; a
  detail pane for the selected row in every selectable list
- History from the server (spec 60 §Stage 3, spec 52 §Client use of history,
  ADR-0006 Stage 3, handoff 84): open obligations, Books totals and Accounts
  movement totals come from the snapshot; the window is filled from
  GET /history/events on every connect and joined to the live stream by `seq`
  and `last_event_seq`; Older / Live controls on Logs, Pipeline, Books and
  Accounts step back through what the server retains
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid
from datetime import datetime
from typing import Any

import httpx
from typing import Optional
from rich.markup import escape as _rich_escape
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.reactive import reactive
from textual.widgets import (
    Button, DataTable, Footer, Header, Label, ListItem, ListView, Log, RichLog,
    Select, Static, TabbedContent, TabPane,
)

from client.widgets import SelectableRichLog


BASE_URL = "http://localhost:8000"
DEFAULT_HISTORY_TICKS = 7
DEFAULT_HISTORY_MAX_LINES = 2000

NO_ROW_SELECTED = "(no row selected)"
NO_EVENT_PAYLOAD = "client notice: this line has no event payload"

# Client-side selector tokens. They are not world ids: every vendor, product
# and Pop option is read from the snapshot (spec 60 §Scope selectors).
SCOPE_ALL = "__all__"
SCOPE_NONE = "__none__"

# Identity of one `containers[]` row of the snapshot (spec 52 §Money storage):
# (product_id, container_ref, holder_id, claim_ref). `holder_id` is None on a
# row that is not a holder's; `claim_ref` is None unless the row is a claim at
# a custodian.
ContainerRowKey = tuple[str, str, Optional[str], Optional[str]]

# Records per page of GET /history/events (spec 51 §Event history query:
# `limit` is 1..5000). A fill or an Older fetch follows `next_after_seq`.
HISTORY_PAGE_LIMIT = 2000

# Spec 60 §Stage 3, Older: "using only that section's event names". The event
# names each windowed list is written from; the same mapping the live dispatch
# uses (`_format_event_line`). Logs lists the lifecycle, command, outcome,
# message and acknowledgement events.
SECTION_EVENTS: dict[str, tuple[str, ...]] = {
    "pipeline-log": ("transaction_intent_event", "fee_accrual_event",
                     "invoice_transaction_event", "settlement_demand_event"),
    "books-log": ("posting_entry_event", "settlement_resolution_event"),
    "accounts-log": ("value_transfer_event",),
    "event-log": ("tick_intake_window_opened", "tick_intake_window_closed",
                  "tick_user_inputs_processed", "tick_committed", "pause_requested",
                  "pause_cancelled", "command_ack", "action_outcome",
                  "operator_message_event", "operator_action_ack_event", "speed_changed"),
}
SECTION_NAMES: dict[str, str] = {
    "pipeline-log": "Pipeline", "books-log": "Books", "accounts-log": "Accounts",
    "event-log": "Logs",
}

# Never recorded by the server (spec 52 §History store), so never a duplicate
# of a filled record: a buffered live one is always applied.
LIFECYCLE_EVENTS = frozenset({
    "world_restarting", "world_restarted", "world_restart_failed", "server_shutdown",
})


class _GenerationMismatch(Exception):
    """A history response for another world generation than the snapshot
    (spec 52 §Client use of history: discard it and read the snapshot again)."""

    def __init__(self, expected, got) -> None:
        super().__init__(f"history is for world generation {got}, snapshot for {expected}")
        self.expected = expected
        self.got = got


class _HistoryPage:
    """Every record of one history query, with the retention the response stated."""

    __slots__ = ("records", "retained_from", "retained_to")

    def __init__(self, records: list[dict], retained_from, retained_to) -> None:
        self.records = records
        self.retained_from = retained_from
        self.retained_to = retained_to


def _e(value: Any) -> str:
    """Render payload text literally inside Rich markup.

    Spec 60 §Display rules, "Literal text": identifiers, ledger and container
    paths and other payload text are shown exactly as received. Brackets in
    them (a path such as `[Funds][OwnFunds][<vendor>]`) are never treated as markup.
    """
    return _rich_escape(str(value))


def _fmt_value(value: Any) -> str:
    """One detail-pane value, nested values in full (spec 60 §Selected-row detail)."""
    if value is None:
        return "null"
    if isinstance(value, (dict, list, tuple)):
        try:
            return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return str(value)
    return str(value)


def _detail_text(title: str, data: dict | None, *sections: tuple[str, dict | None]) -> Text:
    """Build a detail pane: a bold title line, then `key: value` lines in a
    stable (sorted) order, literally (spec 60 §Selected-row detail)."""
    text = Text()
    text.append(title, style="bold")
    if data is not None:
        for key in sorted(data.keys()):
            text.append(f"\n  {key}: {_fmt_value(data[key])}")
    for heading, payload in sections:
        text.append(f"\n{heading}", style="bold")
        if payload is None:
            text.append("\n  (none)")
            continue
        for key in sorted(payload.keys()):
            text.append(f"\n  {key}: {_fmt_value(payload[key])}")
    return text


# ------------------------------------------------------------------ widgets

class StatusBar(Static):
    tick_id: reactive[int] = reactive(0)
    run_mode: reactive[str] = reactive("idle")
    intake_open: reactive[bool] = reactive(False)
    countdown: reactive[str] = reactive("")
    world_generation: reactive[int] = reactive(0)
    # v2 foundations (spec 40 §scenario.start_date, §money): scenario date + currency context.
    simulation_date: reactive[str] = reactive("")
    default_currency: reactive[str] = reactive("")

    def render(self) -> str:
        if self.intake_open or self.run_mode in ("paused", "pause_pending"):
            # When paused, intake is conceptually open — commands queue for next tick
            intake_str = "[green]OPEN[/]"
        else:
            intake_str = "[yellow]CLOSED[/]"

        mode_colors = {
            "running": "green",
            "paused": "cyan",
            "pause_pending": "yellow",
            "restarting": "magenta",
            "shutting_down": "red",
            "offline": "red",
            "idle": "dim",
        }
        color = mode_colors.get(self.run_mode, "white")
        mode_label = self.run_mode.replace("_", " ").upper()
        mode_str = f"[bold {color}]{mode_label}[/]"

        date_str = f"  Date: [bold]{self.simulation_date}[/]" if self.simulation_date else ""
        ccy_str = f"  [dim]{self.default_currency}[/]" if self.default_currency else ""
        countdown_str = f"  [dim]{self.countdown}[/]" if self.countdown else ""
        gen_str = f"  [dim]gen={self.world_generation}[/]"

        return (
            f"[bold]Payments Mogul[/]  "
            f"Tick: [bold]{self.tick_id}[/]"
            f"{date_str}  "
            f"Mode: {mode_str}  "
            f"Intake: {intake_str}"
            f"{countdown_str}"
            f"{ccy_str}"
            f"{gen_str}"
        )


class Banner(Static):
    """Non-error lifecycle notice banner (world_restarting / server_shutdown)."""
    message: reactive[str] = reactive("")

    def render(self) -> str:
        return self.message or ""


# ------------------------------------------------------------------ main app

class MogulApp(App):
    # Layout + accessibility per spec 60 §TUI layout parameters and 12 §TUI scaling:
    # baseline 120x36, control pane 26-32 cols (chose 30), event log min 12 rows with
    # flexible growth, status bar fixed at top, both panes independently focusable.
    CSS = """
    StatusBar {
        height: 1;
        background: $panel;
        padding: 0 1;
    }
    /* Spec 60 §Text client reconnect: the lifecycle banner row hosts the
       Reconnect button (not the run strip). Row collapses when the banner is
       empty and the button hidden. */
    #banner-row {
        height: auto;
    }
    Banner {
        width: 1fr;
        height: auto;
        background: $warning;
        color: $text;
        padding: 0 1;
    }
    #btn-reconnect {
        width: auto;
        min-width: 8;
        height: 3;
        margin: 0 1 0 1;
        display: none;
    }
    #main {
        height: 1fr;
    }
    #run-strip {
        height: auto;
        border: solid $accent;
        padding: 0 1;
        align-vertical: middle;
        /* Spec 12 §TUI scaling: when the strip is wider than the terminal the
           controls stay reachable by scrolling (focus scrolls them into view)
           instead of silently clipping Shutdown / Exit. */
        overflow-x: auto;
    }
    #run-strip Button {
        /* Size to label so Resume / Pause / Next Day / Speed / Reload /
           Shutdown / Exit all fit the 120x36 baseline (spec 60 §TUI layout). */
        width: auto;
        height: 3;
        min-width: 8;
        margin: 0 1 0 0;
    }
    #ack-label {
        width: 1fr;
        margin: 1 0 0 1;
        color: $text-muted;
    }
    #tabs {
        height: 1fr;
    }
    .tab-pane-content {
        height: 1fr;
        padding: 0 1;
        overflow: auto;
    }
    /* Spec 60 §Section layout: a sub-tab bar under the section title; the
       sub-tabs fill the section. */
    .subtabs {
        height: 1fr;
    }
    .subtabs TabPane {
        padding: 0;
    }
    .subtab-content {
        height: 1fr;
    }
    .controls-pane Button {
        width: 100%;
        margin: 0 0 1 0;
    }
    Label {
        margin: 1 0 0 0;
    }
    .section-label {
        margin: 0;
    }
    .scope-row {
        height: auto;
        margin: 0 0 1 0;
    }
    .scope-row Select {
        width: 1fr;
    }
    #event-log, #pipeline-log, #books-log, #accounts-log {
        /* Spec 60 §Logs section sizing: minimum visible event list height 12 rows. */
        min-height: 12;
        height: 1fr;
        border: solid $surface;
    }
    .tree-scroll {
        height: 1fr;
    }
    #books-tree, #accounts-tree, #vendor-info, #pop-info, #world-summary-info {
        height: auto;
        padding: 0 1;
    }
    .agent-controls-row Button {
        width: 1fr;
        margin: 0 1 0 0;
    }
    .agent-controls-row {
        height: 3;
        margin: 0 0 1 0;
    }
    #agent-target-select, #counterparty-select {
        margin: 0 0 1 0;
    }
    .obligations-controls-row, .obligations-actions-row,
    .messages-filters-row, .messages-actions-row {
        height: auto;
        margin: 0 0 1 0;
    }
    .obligations-list, #messages-list {
        height: 1fr;
        min-height: 5;
        border: solid $surface;
        padding: 0 1;
        /* Spec 60 §View E + spec 73 §RR3: horizontal overflow keeps long
           invoice / settlement_demand IDs reachable when row content exceeds
           viewport width. ListView's scroll bars handle native scroll on
           overflow. */
        overflow-x: auto;
        overflow-y: auto;
    }
    .obligations-list ListItem, #messages-list ListItem {
        /* Allow rows to exceed viewport width; the parent's overflow-x:auto
           presents a horizontal scrollbar so operators can pan to long ids. */
        width: auto;
        min-width: 100%;
    }
    /* Spec 60 §Selected-row detail: the pane is vertically scrollable when
       the record is taller than the pane. */
    .row-detail-scroll {
        height: auto;
        max-height: 8;
        border: solid $accent;
        margin: 0 0 1 0;
    }
    .row-detail-pane {
        height: auto;
        padding: 0 1;
    }
    .window-note {
        color: $text-muted;
    }
    /* Spec 60 §Stage 3: Older / Live beside the section label, one row high
       so the Logs list keeps its 12 rows at 120x36 (spec 60 §Logs section
       sizing). */
    .history-row {
        height: 1;
    }
    .history-row .section-label {
        width: auto;
        margin: 0 1 0 0;
    }
    .history-row Button {
        height: 1;
        min-width: 9;
        width: auto;
        border: none;
        padding: 0 1;
        margin: 0 1 0 0;
    }
    .history-note {
        width: 1fr;
        color: $text-muted;
    }
    """

    # Keyboard shortcuts per spec 60 §Accessibility: quick-focus shortcuts for
    # event log and control pane; primary lifecycle controls keyboard-reachable.
    BINDINGS = [
        # Spec 12 §Exit client / 60 §Text client exit: a labeled, documented
        # way to leave the client. Textual's hidden ctrl+q default does not
        # satisfy the spec, so this binding is shown in the footer; it is
        # listed first so the hint survives narrow terminals. Client-local:
        # never calls reload/shutdown (spec 51 §Client session exit).
        ("ctrl+q", "exit_client", "Exit"),
        # Spec 52 §Manual reconnect / 60 §Text client reconnect: works from
        # any section and focus position; no-op while the stream is live.
        ("ctrl+o", "reconnect_client", "Reconnect"),
        ("ctrl+l", "focus_log", "Focus event log"),
        ("ctrl+k", "focus_controls", "Focus control pane"),
        ("ctrl+r", "resume", "Resume"),
        ("ctrl+p", "pause", "Pause"),
        ("ctrl+n", "next_day", "Next Day"),
        ("ctrl+d", "shutdown_server", "Shutdown server"),
        # Spec 60 §Minimum navigation contract: Run / World / Pipeline / Books /
        # Accounts / Obligations / Messages / Logs. Run controls live in the
        # always-visible strip.
        ("f1", "view_world", "World"),
        ("f2", "view_pipeline", "Pipeline"),
        ("f3", "view_books", "Books"),
        ("f4", "view_accounts", "Accounts"),
        ("f5", "view_obligations", "Obligations"),
        ("f6", "view_messages", "Messages"),
        ("f7", "view_logs", "Logs"),
        # Spec 60 §Section layout §Sub-tabs: previous / next sub-tab of the
        # active section. Listed in the footer only while a section with
        # sub-tabs is active (see check_action).
        Binding("shift+left", "subtab_prev", "Prev sub-tab"),
        Binding("shift+right", "subtab_next", "Next sub-tab"),
        # Operator copy of log content. Mouse selection on RichLog already works
        # (ALLOW_SELECT=True); this keyboard action covers the case where the
        # terminal eats mouse drag or the user prefers keyboard-only flow.
        # Copies the currently-focused log's selection (if any) or the whole
        # log body to the system clipboard via OSC 52.
        ("ctrl+c", "copy_focused_log", "Copy log"),
    ]

    # Spec 60 §Section layout: section -> (sub-tab container id, sub-tab pane
    # ids in order). The first id is the first sub-tab.
    SECTION_SUBTABS: dict[str, tuple[str, tuple[str, ...]]] = {
        "tab-world": ("world-subtabs",
                      ("world-summary", "world-agents", "world-pops", "world-controls")),
        "tab-books": ("books-subtabs", ("books-ledgers", "books-movements")),
        "tab-accounts": ("accounts-subtabs", ("accounts-balances", "accounts-movements")),
    }

    LOG_IDS: tuple[str, ...] = ("event-log", "pipeline-log", "books-log", "accounts-log")
    LOG_DETAIL_IDS: dict[str, str] = {
        "pipeline-log": "pipeline-detail",
        "books-log": "books-detail",
        "accounts-log": "accounts-detail",
        "event-log": "event-detail",
    }

    def __init__(self, base_url: str,
                 history_ticks: int | None = None,
                 history_max_lines: int = DEFAULT_HISTORY_MAX_LINES) -> None:
        super().__init__()
        self.base_url = base_url
        self._http = httpx.AsyncClient(base_url=base_url, timeout=5.0)
        # Spec 60 §TUI history window §Depth (ADR-0006 Stages 1 and 2): the
        # depth in ticks and the line cap per list. An explicit depth stays
        # the depth; without one the default is the server's
        # `config.debug_history_default_ticks` from the first snapshot (until
        # then the Stage 1 default stands in). Either is clamped to
        # `config.debug_history_max_ticks`, and the clamp is logged once.
        if history_ticks is not None and int(history_ticks) < 1:
            raise ValueError("history_ticks must be >= 1")
        if int(history_max_lines) < 1:
            raise ValueError("history_max_lines must be >= 1")
        self._requested_history_ticks: int | None = (
            int(history_ticks) if history_ticks is not None else None)
        self.history_ticks: int = (self._requested_history_ticks
                                   if self._requested_history_ticks is not None
                                   else DEFAULT_HISTORY_TICKS)
        self.history_max_lines: int = int(history_max_lines)
        self._clamp_logged: tuple[int, int] | None = None
        # Spec 60 §Stage 3 / spec 52 §Client use of history. The join of a
        # fill with the live stream: live envelopes wait in `_live_buffer`
        # while `_buffering`; `_max_applied_seq` is the highest `seq` of a
        # non-snapshot event applied in this world generation, and
        # `_last_snapshot_seq` the `last_event_seq` of the snapshot applied
        # last, so nothing is applied twice and no older snapshot overrides a
        # newer one. `_fill_epoch` tells a stale fill from the current one.
        self._buffering: bool = False
        self._live_buffer: list[dict] = []
        self._fill_epoch: int = 0
        self._max_applied_seq: int = 0
        self._last_snapshot_seq: int = 0
        # What the server retains, as its last history response stated, and
        # the server's retention depth from the snapshot config.
        self._retained_from_tick: int | None = None
        self._history_max_ticks: int | None = None
        self._last_committed_tick: int | None = None
        # Older / Live per windowed list: fetched lines held at the top of the
        # list, the oldest tick fetched so far, and the fetches in flight.
        self._fetched_lines: dict[str, int] = {lid: 0 for lid in self.LOG_IDS}
        self._fetched_oldest_tick: dict[str, int | None] = {lid: None for lid in self.LOG_IDS}
        self._older_busy: set[str] = set()
        # The tick a line with no tick of its own belongs to: the tick that
        # was current when it was written.
        self._current_tick: int = 0
        # Intake countdown tracking
        self._intake_countdown_start: float | None = None
        self._intake_countdown_ms: int = 0
        self._tick_committed_at: float | None = None
        # Remaining inter-tick wait in ms, as told to us by the server in
        # tick_committed. This already accounts for time consumed by intake +
        # simulation phases, so the TUI doesn't need to do the math itself.
        self._inter_tick_wait_ms: int = 0
        self._in_intake: bool = False
        # Numeric display policy (spec 60 §Numeric presentation rule): counts
        # as integers, amounts at configured decimal scale. Populated from
        # snapshot config.
        self._amount_scale_dp: int = 2
        # Reconnect tracking
        self._server_shutdown_received: bool = False
        self._server_will_restart: bool = False
        self._reconnect_after_ms: int = 2000
        self._reconnect_deadline: float | None = None
        self._reconnect_attempts_since_shutdown: int = 0
        self._max_reconnect_attempts_no_restart: int = 5  # bounded retries when will_restart=false
        self._offline: bool = False
        # Spec 52 §Manual reconnect state. Exactly one SSE worker may exist;
        # `_sse_worker_handle` is how we know whether one is alive.
        self._stream_live: bool = False       # /events stream currently open
        self._connecting: bool = False        # a connect attempt is in flight
        self._exiting: bool = False           # action_exit_client ran
        self._manual_attempt: bool = False    # next attempt was operator-requested
        self._backoff_s: float = 1.0          # unexpected-close backoff (resets on manual)
        self._reconnect_wake: asyncio.Event = asyncio.Event()
        self._sse_worker_handle = None
        # Bounded connect phase (spec 52: at most 10 s); the open stream itself
        # keeps no read timeout. Factory is a seam so tests can stand in a fake
        # server without a socket.
        self._connect_timeout_s: float = 10.0
        self._stream_client_factory = httpx.AsyncClient
        # Agent-controls target (spec 51 §Agent controls: explicit target required).
        # Populated from snapshot as (vendor_id, product_id) pairs become known.
        self._agent_targets: list[tuple[str, str, str]] = []  # (vendor_id, product_id, label)
        self._selected_target_key: str = SCOPE_NONE
        # Spec 60 §World / Controls (ADR-0007): the counterparty of DisableTx /
        # EnableTx, one vendor or one Pop from the snapshot. No default: the
        # two buttons stay disabled until the operator picks one.
        self._counterparties: list[tuple[str, str]] = []  # (id, label)
        self._selected_counterparty: str = SCOPE_NONE
        # Books (ledger) + Accounts (value container) running totals, keyed
        # "product_id::path". Spec 60 §Stage 3, "State from the snapshot":
        # Books totals come from the snapshot's `ledgers[]` and Accounts
        # movement totals from `containers[].movement_net` / `movement_count`;
        # the client no longer accumulates them from events. Movement_net is
        # diagnostic only — authoritative current_balance comes from
        # `_container_balances` (spec 60 §View D).
        self._books_by_path: dict[str, dict] = {}
        self._accounts_by_path: dict[str, dict] = {}
        # Spec 52 §Container balance visibility contract and §Money storage:
        # (product_id, container_ref, holder_id, claim_ref) -> snapshot row
        # dict. `holder_id` and `claim_ref` are None on a row that has none.
        self._container_balances: dict[ContainerRowKey, dict] = {}
        # Track world identity so we can detect a server restart (same process
        # reload OR new process via dev.py wrapper) and wipe stale state.
        # `world_generation` increments on in-process reloads; on a process
        # restart the new server starts at generation 0 with tick_id 0 so we
        # also fall back to "tick_id moved backwards" as a restart signal.
        self._last_world_generation: Optional[int] = None
        self._last_tick_id: Optional[int] = None
        # Speed pacing (spec 51 §Speed / 52 §Set speed). Cycle button steps
        # through 1× → 2× → 3× → 1×; label reflects the server's authoritative
        # value (updated via speed_changed event + state_snapshot).
        self._speed_multiplier: float = 1.0
        self._speed_cycle: tuple[float, ...] = (1.0, 2.0, 3.0)
        # v4 Obligations + Messages state.
        # _invoices: invoice_id -> invoice payload. Open obligations come from
        #   the snapshot's `obligations[]` (spec 60 §Stage 3); closed ones of
        #   the window from the invoice and settlement events.
        # _resolutions: invoice_id -> latest resolution dict.
        # _invoice_closed_tick: invoice_id -> the tick that closed it (the
        #   `paid` settlement's tick, or the issue tick when payable=false).
        #   Only closed obligations are windowed (spec 60 §Open obligation).
        # _invoice_seq: invoice_id -> `seq` of the event that added it (0 when
        #   the snapshot did), the join with `last_event_seq`: a snapshot that
        #   does not list an open invoice it already reflects has closed it.
        # _on_hold: invoice_id -> held, from `obligations[].on_hold` and the
        #   accepted hold / release_hold acknowledgements since.
        # _messages: list of operator_message_event dicts with local `read`
        #   and `_tick` (the tick the message arrived in).
        # _obligations_selected_entity: (entity_type, entity_id) for actions.
        self._invoices: dict[str, dict] = {}
        self._resolutions: dict[str, dict] = {}
        self._invoice_closed_tick: dict[str, int] = {}
        self._invoice_seq: dict[str, int] = {}
        self._on_hold: dict[str, bool] = {}
        self._messages: list[dict] = []
        self._obligations_selected_entity: Optional[tuple[str, str]] = None
        self._messages_selected_id: Optional[str] = None
        # Row keys currently shown in the two ListViews, so a refresh that
        # keeps the same rows updates labels in place (spec 60 §Stable lists).
        self._obligation_row_keys: Optional[list[str]] = None
        self._message_row_keys: Optional[list[str]] = None
        self._obligation_row_texts: dict[str, str] = {}
        self._message_row_texts: dict[str, str] = {}
        # Known agent ids for obligation/message selectors.
        self._known_agent_ids: list[str] = []
        # Spec 60 §Selected-row detail: each log line has one entry here, in
        # lock-step with the widget's lines. A stream event line carries
        # {"event", "data", "tick"}; a client notice {"event": None, "text", "tick"}.
        self._log_payloads: dict[str, list[dict]] = {lid: [] for lid in self.LOG_IDS}
        # Spec 60 §Display rules, "Once per tick": blocks whose source changed
        # since their last render. Flushed on the post-commit snapshot, when
        # their section is shown, and at once on an operator action.
        self._dirty: set[str] = set()
        # Spec 60 §Scope selectors: the chosen value per selector (None =
        # default) and the option lists last written to each Select.
        self._scope: dict[str, Optional[str]] = {}
        self._select_options: dict[str, list[tuple[str, str]]] = {}
        # The value last written to each scope Select, so its echoed Changed
        # message is told apart from an operator's choice.
        self._select_value_seen: dict[str, Optional[str]] = {}
        # Last snapshot and last tick summary, so a selector change can
        # re-render a World sub-tab without waiting for the next tick.
        self._last_snapshot: Optional[dict] = None
        self._last_tick_summary: Optional[dict] = None
        self._mal_id: Optional[str] = None

    # ------------------------------------------------------------------ compose

    def _window_note(self) -> str:
        """Spec 60 §Depth: each windowed list states the depth and that older
        entries are not held."""
        return (f"Window: last {self.history_ticks} ticks, at most "
                f"{self.history_max_lines} lines · older entries are not held")

    def _log_hint_text(self) -> str:
        return (f"[dim]{self._window_note()}[/]  "
                "[dim]Click a line or ↑/↓ to select · Shift+click / Shift+↑/↓ extend · "
                "Ctrl+A all · Esc clear · Ctrl+C copy selection[/]")

    def _log_hint(self) -> Static:
        return Static(self._log_hint_text(), classes="log-hint window-note")

    def _obligations_note_text(self) -> str:
        return (f"[dim]Invoices (fee + settlement_demand) · open obligations are "
                f"kept until closed · closed ones: {_e(self._window_note())}[/]")

    def _messages_note_text(self) -> str:
        return (f"[dim]Unread messages are kept until read · read ones: "
                f"{_e(self._window_note())}[/]")

    def _refresh_window_notes(self) -> None:
        """Spec 60 §Depth: each windowed list states the depth; when the depth
        changes (set from the snapshot or clamped) the notes follow."""
        for note in self.query(".window-note"):
            if not isinstance(note, Static):
                continue
            if note.has_class("log-hint"):
                note.update(self._log_hint_text())
            elif note.has_class("obligations-note"):
                note.update(self._obligations_note_text())
            elif note.has_class("messages-note"):
                note.update(self._messages_note_text())

    def _apply_history_settings(self, cfg: dict) -> None:
        """Spec 60 §Depth, Stage 2: without `--history-ticks` the depth is
        `config.debug_history_default_ticks`; a depth above
        `config.debug_history_max_ticks` is clamped to it and the clamp is
        logged once."""
        def _int(value) -> int | None:
            return value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else None
        default = _int(cfg.get("debug_history_default_ticks"))
        maximum = _int(cfg.get("debug_history_max_ticks"))
        if maximum is not None:
            self._history_max_ticks = maximum
        if self._requested_history_ticks is not None:
            depth = self._requested_history_ticks
        elif default is not None:
            depth = default
        else:
            depth = self.history_ticks
        if maximum is not None and depth > maximum:
            if self._clamp_logged != (depth, maximum):
                self._clamp_logged = (depth, maximum)
                self._log_line(
                    f"[yellow]history depth[/] {depth} ticks exceeds the server's "
                    f"debug_history_max_ticks {maximum}; clamped to {maximum}")
            depth = maximum
        if depth != self.history_ticks:
            self.history_ticks = depth
            self._refresh_window_notes()

    def _detail_pane(self, widget_id: str) -> VerticalScroll:
        return VerticalScroll(
            Static(NO_ROW_SELECTED, id=widget_id, classes="row-detail-pane"),
            classes="row-detail-scroll",
        )

    def _history_row(self, log_id: str, label: str | None = None) -> Horizontal:
        """Spec 60 §Stage 3, Older / Live: the two controls of a windowed
        list, keyboard reachable (focusable buttons), with the note that
        states why Older is disabled or what it would fetch. Shares the row
        with the section label so the list keeps its height."""
        children: list = []
        if label:
            children.append(Label(label, classes="section-label"))
        children += [
            Button("◀ Older", id=f"older-{log_id}", classes="history-btn", disabled=True),
            Button("● Live", id=f"live-{log_id}", classes="history-btn"),
            Static("", id=f"hnote-{log_id}", classes="history-note"),
        ]
        return Horizontal(*children, classes="history-row")

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield StatusBar(id="status")
        # Spec 60 §Text client reconnect: `ReconnectClient` lives in the
        # lifecycle banner row. Hidden while the event stream is live;
        # disabled while a connection attempt is in progress.
        with Horizontal(id="banner-row"):
            yield Banner(id="banner")
            yield Button("⟲  Reconnect", id="btn-reconnect", variant="primary",
                         classes="session-btn")
        # Spec 60 §TUI layout: run strip is the always-visible section for timing
        # controls + world-scoped controls (reload, shutdown). Agent-scoped controls
        # live in the World tab alongside the target selector so users can see
        # which vendor/product a command targets.
        with Horizontal(id="run-strip"):
            yield Button("▶  Resume", id="btn-resume", variant="success")
            yield Button("⏸  Pause", id="btn-pause", variant="warning")
            yield Button("⏭  Next Day", id="btn-next-day", variant="primary")
            # Spec 51 §Speed / 52 §Set speed: cycle 1× → 2× → 3× → 1×.
            # Label reflects server's authoritative speed_multiplier.
            yield Button("Speed: 1×", id="btn-speed", variant="default")
            yield Button("⟳  Reload Config", id="btn-reload",
                         variant="primary", classes="world-btn")
            yield Button("⛔  Shutdown", id="btn-shutdown",
                         variant="error", classes="world-btn")
            # Spec 60 §Text client exit: `ExitClient` is a client-session
            # control, not a world control. It leaves the TUI and restores the
            # terminal; the server keeps running. Never disabled, so it works
            # in every run mode including shutting_down / offline.
            yield Button("⏏  Exit", id="btn-exit", variant="default",
                         classes="session-btn")
            yield Static("", id="ack-label")
        # Spec 60 §Minimum navigation contract: baseline required sections are
        # Run/World/Pipeline/Books/Accounts/Obligations/Messages/Logs.
        with TabbedContent(id="tabs", initial="tab-world"):
            # Spec 60 §Section layout: World = Summary, Agents, Pops, Controls.
            with TabPane("World [F1]", id="tab-world"):
                with Vertical(classes="tab-pane-content"):
                    with TabbedContent(id="world-subtabs", initial="world-summary",
                                       classes="subtabs"):
                        with TabPane("Summary", id="world-summary"):
                            with VerticalScroll(classes="subtab-content tree-scroll"):
                                yield Static("(no snapshot yet)", id="world-summary-info")
                        with TabPane("Agents", id="world-agents"):
                            with Vertical(classes="subtab-content"):
                                with Horizontal(classes="scope-row"):
                                    yield Select(
                                        options=[("(no agents)", SCOPE_NONE)],
                                        prompt="Vendor or MAL",
                                        id="world-agent-select",
                                        allow_blank=False,
                                    )
                                with VerticalScroll(classes="tree-scroll"):
                                    yield Static("(no snapshot yet)", id="vendor-info")
                        with TabPane("Pops", id="world-pops"):
                            with Vertical(classes="subtab-content"):
                                with Horizontal(classes="scope-row"):
                                    yield Select(
                                        options=[("(no pops)", SCOPE_NONE)],
                                        prompt="Pop",
                                        id="world-pop-select",
                                        allow_blank=False,
                                    )
                                with VerticalScroll(classes="tree-scroll"):
                                    yield Static("(no snapshot yet)", id="pop-info")
                        with TabPane("Controls", id="world-controls"):
                            with VerticalScroll(classes="subtab-content"):
                                yield Label("── Agent Controls (explicit target) ──",
                                            classes="section-label")
                                # Select populated from snapshot; required-target
                                # contract per spec 51 §Agent controls.
                                yield Select(
                                    options=[("(no target)", SCOPE_NONE)],
                                    prompt="Select vendor / product target",
                                    id="agent-target-select",
                                    allow_blank=False,
                                )
                                with Horizontal(classes="agent-controls-row"):
                                    yield Button("Open OB", id="btn-open-ob")
                                    yield Button("Close OB", id="btn-close-ob", variant="error")
                                with Horizontal(classes="agent-controls-row"):
                                    yield Button("Open TX", id="btn-open-tx")
                                    yield Button("Close TX", id="btn-close-tx", variant="error")
                                # Spec 60 §World / Controls (ADR-0007): the
                                # target above is the creditor product; this
                                # selector names the one counterparty.
                                yield Label("── Counterparty gate (DisableTx / EnableTx) ──",
                                            classes="section-label")
                                yield Select(
                                    options=[("(no counterparty)", SCOPE_NONE)],
                                    prompt="Select counterparty",
                                    id="counterparty-select",
                                    allow_blank=False,
                                )
                                with Horizontal(classes="agent-controls-row"):
                                    yield Button("Enable TX for counterparty",
                                                 id="btn-enable-tx", disabled=True)
                                    yield Button("Disable TX for counterparty",
                                                 id="btn-disable-tx", variant="error",
                                                 disabled=True)
            with TabPane("Pipeline [F2]", id="tab-pipeline"):
                with Vertical(classes="tab-pane-content"):
                    yield self._history_row(
                        "pipeline-log", "Intents (original + routed) · Fees · Transfers · Invoices")
                    yield self._log_hint()
                    yield SelectableRichLog(id="pipeline-log", highlight=True, markup=True,
                                            auto_scroll=True)
                    yield Label("── Detail (selected row) ──", classes="section-label")
                    yield self._detail_pane("pipeline-detail")
            # Spec 60 §Section layout: Books = Ledgers, Movements.
            with TabPane("Books [F3]", id="tab-books"):
                with Vertical(classes="tab-pane-content"):
                    with TabbedContent(id="books-subtabs", initial="books-ledgers",
                                       classes="subtabs"):
                        with TabPane("Ledgers", id="books-ledgers"):
                            with Vertical(classes="subtab-content"):
                                with Horizontal(classes="scope-row"):
                                    yield Select(
                                        options=[("All", SCOPE_ALL)],
                                        prompt="Product",
                                        id="books-scope-select",
                                        allow_blank=False,
                                    )
                                with VerticalScroll(classes="tree-scroll"):
                                    yield Static("(no postings yet)", id="books-tree")
                        with TabPane("Movements", id="books-movements"):
                            with Vertical(classes="subtab-content"):
                                yield self._history_row("books-log", "Postings · Settlements")
                                yield self._log_hint()
                                yield SelectableRichLog(id="books-log", highlight=True,
                                                        markup=True, auto_scroll=True)
                                yield Label("── Detail (selected row) ──",
                                            classes="section-label")
                                yield self._detail_pane("books-detail")
            # Spec 60 §Section layout: Accounts = Balances, Movements.
            with TabPane("Accounts [F4]", id="tab-accounts"):
                with Vertical(classes="tab-pane-content"):
                    with TabbedContent(id="accounts-subtabs", initial="accounts-balances",
                                       classes="subtabs"):
                        with TabPane("Balances", id="accounts-balances"):
                            with Vertical(classes="subtab-content"):
                                with Horizontal(classes="scope-row"):
                                    yield Select(
                                        options=[("All", SCOPE_ALL)],
                                        prompt="Product",
                                        id="accounts-scope-select",
                                        allow_blank=False,
                                    )
                                    yield Select(
                                        options=[("All Pops", SCOPE_ALL)],
                                        prompt="Pop",
                                        id="accounts-pop-select",
                                        allow_blank=False,
                                    )
                                with VerticalScroll(classes="tree-scroll"):
                                    yield Static("(no transfers yet)", id="accounts-tree")
                        with TabPane("Movements", id="accounts-movements"):
                            with Vertical(classes="subtab-content"):
                                yield self._history_row("accounts-log", "Transfers")
                                yield self._log_hint()
                                yield SelectableRichLog(id="accounts-log", highlight=True,
                                                        markup=True, auto_scroll=True)
                                yield Label("── Detail (selected row) ──",
                                            classes="section-label")
                                yield self._detail_pane("accounts-detail")
            # Spec 60 §View E — Obligations (agent-scoped invoices + demands).
            with TabPane("Obligations [F5]", id="tab-obligations"):
                with Vertical(classes="tab-pane-content"):
                    yield Label("[bold]Agent-scoped obligations[/] — creditor/debtor "
                                "perspectives, issued/received queues",
                                classes="section-label")
                    with Horizontal(classes="obligations-controls-row"):
                        yield Select(
                            options=[("(no agent)", SCOPE_NONE)],
                            prompt="Agent",
                            id="obligations-agent-select",
                            allow_blank=False,
                        )
                        yield Select(
                            options=[("Creditor", "creditor"), ("Debtor", "debtor")],
                            prompt="Perspective",
                            id="obligations-role-select",
                            value="creditor",
                            allow_blank=False,
                        )
                        yield Select(
                            options=[("Issued", "issued"), ("Received", "received")],
                            prompt="Queue",
                            id="obligations-queue-select",
                            value="issued",
                            allow_blank=False,
                        )
                    yield Static(self._obligations_note_text(),
                                 classes="window-note obligations-note")
                    # Spec 60 §View E + spec 73 §R6: scrollable list of
                    # rows with selected-row highlight; status color tags.
                    # Buttons stay disabled until a payable entity is selected.
                    yield ListView(id="obligations-list", classes="obligations-list")
                    yield Static(
                        "[dim]Use ↑/↓ + Enter in the list to select; non-payable "
                        "entities keep payment actions disabled.[/]",
                        id="obligations-selection-hint",
                    )
                    with Horizontal(classes="obligations-actions-row"):
                        yield Button("Pay Now", id="btn-pay-now",
                                     variant="success", disabled=True)
                        yield Button("Hold", id="btn-hold",
                                     variant="warning", disabled=True)
                        yield Button("Release Hold", id="btn-release-hold",
                                     variant="primary", disabled=True)
                    yield Label("── Detail (selected invoice) ──", classes="section-label")
                    yield self._detail_pane("obligations-detail")
            # Spec 60 §View F — Messages (operator attention queue).
            with TabPane("Messages [F6]", id="tab-messages"):
                with Vertical(classes="tab-pane-content"):
                    yield Label("[bold]Operator Messages[/] — informational; actions are "
                                "entity-bound in Obligations", classes="section-label")
                    with Horizontal(classes="messages-filters-row"):
                        yield Select(
                            options=[("All", SCOPE_ALL),
                                     ("info", "info"),
                                     ("warning", "warning"),
                                     ("critical", "critical")],
                            prompt="Severity",
                            id="messages-severity-select",
                            value=SCOPE_ALL,
                            allow_blank=False,
                        )
                        yield Select(
                            options=[("All agents", SCOPE_ALL)],
                            prompt="Agent",
                            id="messages-agent-select",
                            value=SCOPE_ALL,
                            allow_blank=False,
                        )
                        yield Select(
                            options=[("All", "all"), ("Unread", "unread")],
                            prompt="Read state",
                            id="messages-read-select",
                            value="all",
                            allow_blank=False,
                        )
                    yield Static(self._messages_note_text(),
                                 classes="window-note messages-note")
                    yield ListView(id="messages-list")
                    with Horizontal(classes="messages-actions-row"):
                        # Spec 73 §R7: controls are selection-scoped + disabled
                        # when no message is selected. Drill-through additionally
                        # disabled when selected message lacks correlation.
                        yield Button("Mark read", id="btn-messages-mark-read",
                                     variant="primary", disabled=True)
                        yield Button("Open in Obligations", id="btn-messages-drill",
                                     variant="success", disabled=True)
                    yield Label("── Detail (selected message) ──", classes="section-label")
                    yield self._detail_pane("messages-detail")
            with TabPane("Logs [F7]", id="tab-logs"):
                with Vertical(classes="tab-pane-content"):
                    yield self._history_row("event-log", "── Recent Events ──")
                    yield self._log_hint()
                    yield SelectableRichLog(id="event-log", highlight=True, markup=True,
                                            auto_scroll=True)
                    yield Label("── Detail (selected row) ──", classes="section-label")
                    yield self._detail_pane("event-detail")
        yield Footer()

    def on_mount(self) -> None:
        self._start_sse_worker()
        self.run_worker(self._poll_snapshot(), exclusive=False)
        self.set_interval(0.1, self._update_countdown)

    # ------------------------------------------------------------------ SSE worker with reconnect

    RECONNECT_HINT = "Press Ctrl+O or Reconnect."

    def _start_sse_worker(self) -> None:
        """Start the SSE worker unless one is already alive.

        Spec 52 §Manual reconnect: a client never holds more than one event
        stream or retry loop. The worker exits only into the offline state
        (or on Exit), so a finished handle means it is safe to start again.
        """
        handle = self._sse_worker_handle
        if handle is not None and not handle.is_finished:
            return
        self._offline = False
        self._sse_worker_handle = self.run_worker(
            self._sse_worker(), exclusive=False, name="sse-stream",
        )

    def _set_reconnect_button(self, visible: bool, disabled: bool = False) -> None:
        try:
            btn = self.query_one("#btn-reconnect", Button)
        except Exception:
            return
        btn.display = visible
        btn.disabled = disabled

    async def _sse_worker(self) -> None:
        while not self._offline and not self._exiting:
            self._reconnect_deadline = None
            # Attempt starts: button visible but disabled, status shows
            # "Connecting…" (spec 60 §Text client reconnect).
            self._connecting = True
            manual = self._manual_attempt
            self._manual_attempt = False
            had_shutdown = self._server_shutdown_received
            self._set_reconnect_button(visible=True, disabled=True)
            # Banner is shown whenever the button is (spec 60).
            self._set_banner(f"⟲  Connecting to {self.base_url} …")
            try:
                # Bounded connect phase; the open stream has no read timeout.
                timeout = httpx.Timeout(None, connect=self._connect_timeout_s)
                async with self._stream_client_factory(timeout=timeout) as client:
                    async with client.stream("GET", f"{self.base_url}/events") as resp:
                        # Successful connect — leave offline/connecting state and
                        # reset transient counters.
                        self._connecting = False
                        self._stream_live = True
                        self._backoff_s = 1.0
                        self._reconnect_attempts_since_shutdown = 0
                        self._server_shutdown_received = False
                        self._server_will_restart = False
                        self._set_reconnect_button(visible=False)
                        self._set_banner("")
                        if had_shutdown:
                            # Spec 52 §Manual reconnect §Success: after a
                            # server_shutdown the server is a new session —
                            # clear accumulated state even if tick id and
                            # world generation look unchanged. Forget the
                            # restart trackers so the snapshot does not reset
                            # a second time.
                            self._last_world_generation = None
                            self._last_tick_id = None
                            self._reset_world_state("reconnected_after_server_shutdown")
                        self._log_line(
                            f"[green]SSE connected[/] ({_e(self.base_url)}/events)"
                            + (" after manual reconnect" if manual else "")
                        )
                        # Spec 60 §Stage 3, "Fill on connect": read the snapshot
                        # (run_mode, tick, obligations, totals) and the last N
                        # ticks of history, then join the live stream by seq.
                        # Live envelopes wait in order until the fill is applied.
                        self._begin_fill()
                        buffer = ""
                        async for chunk in resp.aiter_text():
                            buffer += chunk
                            while "\n\n" in buffer:
                                block, buffer = buffer.split("\n\n", 1)
                                for line in block.splitlines():
                                    if line.startswith("data: "):
                                        try:
                                            envelope = json.loads(line[6:])
                                            self.on_server_event(envelope)
                                        except json.JSONDecodeError:
                                            pass
            except Exception as exc:
                if manual:
                    # Spec 52 §Manual reconnect: each manual request and its
                    # outcome, including the failure reason, is logged.
                    self._log_line(f"[red]reconnect failed[/]: {_e(repr(exc))}")
                elif not self._server_shutdown_received:
                    self._log_line(f"[red]SSE error: {_e(exc)}[/]")
                # else — spec 52 §Shutdown: close after a received
                # `server_shutdown` is an expected lifecycle transition; do NOT
                # render a transport error. Banner already reflects shutdown.
            finally:
                self._stream_live = False
                self._connecting = False
                # The stream is gone: a fill still in progress has nothing to
                # join. Apply what the stream delivered, in order, so the
                # close decision below sees a received server_shutdown.
                self._abort_fill()
            if self._exiting:
                break

            # Stream closed — decide reconnect strategy (52-realtime-ui-protocol §Shutdown)
            if self._server_shutdown_received:
                self._reconnect_attempts_since_shutdown += 1
                if (not self._server_will_restart
                        and self._reconnect_attempts_since_shutdown
                        > self._max_reconnect_attempts_no_restart):
                    self._offline = True
                    self._set_status_run_mode("offline")
                    # Spec 60 §Text client reconnect: offline is not terminal;
                    # the banner names both ways to act.
                    self._set_banner(
                        f"⚠  Server offline (will not restart). {self.RECONNECT_HINT}"
                    )
                    self._set_reconnect_button(visible=True, disabled=False)
                    self._log_line(
                        "[red]Reconnect halted: will_restart=false and bounded "
                        f"retry limit ({self._max_reconnect_attempts_no_restart}) reached; "
                        "press Ctrl+O or Reconnect to try again[/]"
                    )
                    break
                delay = self._reconnect_after_ms / 1000
                self._log_line(
                    f"[yellow]Reconnect attempt {self._reconnect_attempts_since_shutdown} "
                    f"in {delay:.1f}s (will_restart={self._server_will_restart})[/]"
                )
                self._set_banner(
                    f"⚠  Server shut down (will_restart={self._server_will_restart}). "
                    f"Retrying in {delay:.1f}s. {self.RECONNECT_HINT}"
                )
            else:
                delay = self._backoff_s
                self._log_line(f"[red]Unexpected stream close; retry in {delay:.1f}s[/]")
                self._backoff_s = min(self._backoff_s * 2, 30.0)
                # Spec 60: banner shown whenever the button is, including
                # after an unexpected stream loss.
                self._set_banner(
                    f"⚠  Event stream unavailable. Retrying in {delay:.1f}s. {self.RECONNECT_HINT}"
                )
            self._set_reconnect_button(visible=True, disabled=False)
            self._reconnect_deadline = time.monotonic() + delay
            # Wait out the delay, or wake early on a manual request / exit.
            self._reconnect_wake.clear()
            try:
                await asyncio.wait_for(self._reconnect_wake.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass

    def _set_status_run_mode(self, mode: str) -> None:
        try:
            self.query_one("#status", StatusBar).run_mode = mode
        except Exception:
            pass

    async def _fetch_snapshot(self, *, log_failure: bool = False) -> dict | None:
        """GET /snapshot, or None when it cannot be read."""
        try:
            r = await self._http.get("/snapshot")
        except Exception as exc:
            if log_failure:
                self._log_line(f"[red]snapshot read failed[/]: {_e(exc)}")
            return None
        if r.status_code != 200:
            if log_failure:
                self._log_line(f"[red]snapshot read failed[/]: HTTP {_e(r.status_code)}")
            return None
        try:
            body = r.json()
        except Exception:
            return None
        return body if isinstance(body, dict) else None

    async def _refresh_snapshot(self) -> None:
        """Fetch /snapshot and apply it (startup poll, and after a history
        response for another world generation)."""
        snap = await self._fetch_snapshot()
        if snap is None:
            return
        try:
            self._apply_snapshot(snap)
        except Exception as exc:  # a malformed snapshot must not end the worker
            self._log_line(f"[red]snapshot apply failed[/]: {_e(repr(exc))}")

    async def _poll_snapshot(self) -> None:
        await asyncio.sleep(0.5)
        # The connect fill reads the snapshot itself; this poll only covers a
        # start without a stream.
        if self._stream_live or self._buffering:
            return
        await self._refresh_snapshot()

    # ------------------------------------------------------------------ history from the server (ADR-0006 Stage 3, spec 60 §Stage 3)

    def _begin_fill(self) -> None:
        """Start the fill of the window after a connect. From now until the
        fill is applied, live envelopes wait in `_live_buffer`."""
        self._fill_epoch += 1
        self._buffering = True
        self._live_buffer = []
        self.run_worker(self._fill_window(self._fill_epoch), exclusive=False,
                        name="history-fill")

    def _end_fill(self, epoch: int) -> None:
        """Apply the live envelopes that waited during the fill, each once
        (spec 52 §Client use of history), and go live."""
        if epoch != self._fill_epoch or not self._buffering:
            return
        self._buffering = False
        buffered, self._live_buffer = self._live_buffer, []
        for envelope in buffered:
            if self._should_apply_buffered(envelope):
                self._apply_envelope(envelope, live=True)
        self._refresh_history_controls()

    def _abort_fill(self) -> None:
        """The stream closed while a fill was in progress: stop waiting for
        it (the next connect fills again) and apply what the stream delivered."""
        self._end_fill(self._fill_epoch)

    def _should_apply_buffered(self, envelope: dict) -> bool:
        """The join rule for a live envelope that waited during the fill:
        a lifecycle event is never recorded, so it is never a duplicate; a
        snapshot is applied only when it is newer than the one applied; any
        other event is applied unless a record with its `seq` already was."""
        event_type = envelope.get("event", "")
        if event_type in LIFECYCLE_EVENTS:
            return True
        if event_type == "state_snapshot":
            data = envelope.get("data")
            last = data.get("last_event_seq") if isinstance(data, dict) else None
            if not (isinstance(last, int) and not isinstance(last, bool)):
                return True
            return last > self._last_snapshot_seq
        seq = envelope.get("seq")
        if isinstance(seq, int) and not isinstance(seq, bool):
            return seq > self._max_applied_seq
        return True

    async def _fill_window(self, epoch: int) -> None:
        """Spec 60 §Stage 3, "Fill on connect": read the snapshot, then the
        last N ticks the server retains, apply the records in `seq` order and
        hand over to the live stream. A history response for another world
        generation is discarded and the snapshot read again; a failed request
        is logged and the client shows what it has (criteria 8 and 9)."""
        try:
            for _attempt in range(3):
                snap = await self._fetch_snapshot(log_failure=True)
                if epoch != self._fill_epoch or not self._buffering:
                    return
                if snap is None:
                    self._log_line("[red]history fill skipped[/]: no snapshot; "
                                   "showing live events only")
                    return
                self._apply_snapshot(snap)
                generation = snap.get("world_generation")
                tick = snap.get("tick_id", 0)
                if not (isinstance(tick, int) and not isinstance(tick, bool)):
                    tick = 0
                from_tick = max(0, tick - self.history_ticks + 1)
                try:
                    page = await self._fetch_history(from_tick=from_tick,
                                                     expect_generation=generation)
                except _GenerationMismatch as exc:
                    if epoch != self._fill_epoch or not self._buffering:
                        return
                    self._log_line(
                        f"[yellow]history fill[/] discarded: the response is for world "
                        f"generation {_e(exc.got)}, the snapshot for {_e(exc.expected)}; "
                        "reading the snapshot again")
                    continue
                except Exception as exc:
                    if epoch != self._fill_epoch or not self._buffering:
                        return
                    self._log_line(f"[red]history fill failed[/]: {_e(exc)}; "
                                   "showing live events only")
                    return
                if epoch != self._fill_epoch or not self._buffering:
                    return
                self._note_retention(page)
                applied = await self._apply_records(page.records, epoch)
                if epoch != self._fill_epoch or not self._buffering:
                    return
                await self._backfill_closed_invoices(from_tick, generation)
                if epoch != self._fill_epoch or not self._buffering:
                    return
                # Lines held from before a reconnect that are now outside the
                # window leave at once, not at the next commit.
                self._trim_history(tick)
                retained = (f"; the server retains ticks from {page.retained_from}"
                            if page.retained_from is not None else "")
                self._log_line(
                    f"[green]history filled[/] ticks {from_tick}–{tick}: {applied} events "
                    f"from the server{retained}")
                return
            self._log_line("[red]history fill abandoned[/]: the world generation changed "
                           "on every attempt; showing live events only")
        except Exception as exc:  # the worker must never take the app down
            self._log_line(f"[red]history fill failed[/]: {_e(repr(exc))}")
        finally:
            self._end_fill(epoch)

    async def _fetch_history(self, *, from_tick: int, to_tick: int | None = None,
                             events: tuple[str, ...] | None = None,
                             expect_generation=None) -> _HistoryPage:
        """Every record of one query to GET /history/events (spec 51 §Event
        history query), following `next_after_seq` until it is null."""
        records: list[dict] = []
        retained_from = None
        retained_to = None
        after_seq: int | None = None
        while True:
            params: list[tuple[str, Any]] = [("from_tick", from_tick),
                                             ("limit", HISTORY_PAGE_LIMIT)]
            if to_tick is not None:
                params.append(("to_tick", to_tick))
            for name in events or ():
                params.append(("event", name))
            if after_seq is not None:
                params.append(("after_seq", after_seq))
            r = await self._http.get("/history/events", params=params)
            if r.status_code != 200:
                reason = ""
                try:
                    detail = r.json().get("detail")
                    if isinstance(detail, dict):
                        reason = str(detail.get("rejection_reason") or "")
                except Exception:
                    pass
                raise RuntimeError(f"GET /history/events returned HTTP {r.status_code}"
                                   + (f" ({reason})" if reason else ""))
            body = r.json()
            if not isinstance(body, dict):
                raise RuntimeError("GET /history/events returned no object")
            if expect_generation is not None and body.get("world_generation") != expect_generation:
                raise _GenerationMismatch(expect_generation, body.get("world_generation"))
            retained_from = body.get("retained_from_tick")
            retained_to = body.get("retained_to_tick")
            page_records = body.get("events") or []
            records.extend(rec for rec in page_records if isinstance(rec, dict))
            after_seq = body.get("next_after_seq")
            if not (isinstance(after_seq, int) and not isinstance(after_seq, bool)):
                break
        return _HistoryPage(records, retained_from, retained_to)

    async def _backfill_closed_invoices(self, from_tick: int, generation) -> None:
        """Spec 60 §Stage 3: a closed obligation of the last N ticks is
        listed after a connect. Its settlement is in the filled window, but
        its invoice may have been issued before it; those invoice events are
        read with one filtered query over the older retained ticks. A
        failure here is logged and costs only those rows."""
        missing = {inv_id for inv_id in self._resolutions if inv_id not in self._invoices}
        if not missing or from_tick <= 0:
            return
        oldest = self._retained_from_tick if self._retained_from_tick is not None else 0
        if oldest > from_tick - 1:
            return
        try:
            page = await self._fetch_history(from_tick=oldest, to_tick=from_tick - 1,
                                             events=("invoice_transaction_event",),
                                             expect_generation=generation)
        except Exception as exc:
            self._log_line(f"[yellow]history fill[/]: invoices closed in the window could not "
                           f"be read: {_e(exc)}")
            return
        if self._last_world_generation != generation:
            return
        for rec in page.records:
            data = rec.get("data")
            if not isinstance(data, dict):
                continue
            inv_id = data.get("invoice_id")
            if inv_id not in missing:
                continue
            resolution = self._resolutions.get(inv_id) or {}
            if not data.get("payable", True):
                closed_tick = rec.get("tick_id")
                if not (isinstance(closed_tick, int) and not isinstance(closed_tick, bool)):
                    closed_tick = self._entry_tick(data)
            elif resolution.get("final_status") == "paid":
                closed_tick = self._entry_tick(resolution)
            else:
                # Payable, not paid, yet not an open obligation of the
                # snapshot: nothing the window can list.
                continue
            self._invoices[inv_id] = data
            seq = rec.get("seq")
            if isinstance(seq, int) and not isinstance(seq, bool):
                self._invoice_seq[inv_id] = seq
            self._invoice_closed_tick[inv_id] = closed_tick
        self._dirty.add("obligations")

    def _note_retention(self, page: _HistoryPage) -> None:
        if isinstance(page.retained_from, int) and not isinstance(page.retained_from, bool):
            known = self._retained_from_tick
            self._retained_from_tick = (page.retained_from if known is None
                                        else max(known, page.retained_from))

    async def _apply_records(self, records: list[dict], epoch: int) -> int:
        """Apply history records in `seq` order as filled lines (and state
        the lines carry: closed obligations of the window, unread messages).
        A record whose `seq` was already applied is skipped (spec 52 §Client
        use of history). Yields to the event loop now and then so the client
        takes input while a fill is in progress (criterion 19)."""
        applied = 0
        for index, rec in enumerate(records):
            seq = rec.get("seq")
            if isinstance(seq, int) and not isinstance(seq, bool) and seq <= self._max_applied_seq:
                continue
            tick = rec.get("tick_id")
            if not (isinstance(tick, int) and not isinstance(tick, bool)):
                tick = None
            self._apply_envelope({"event": rec.get("event"), "data": rec.get("data"),
                                  "seq": seq}, live=False, record_tick=tick)
            applied += 1
            if index % 200 == 199:
                await asyncio.sleep(0)
                if epoch != self._fill_epoch or not self._buffering:
                    break
        return applied

    # ---- Older / Live (spec 60 §Stage 3)

    def _oldest_held_tick(self, log_id: str) -> int:
        """The oldest tick a section holds: the oldest tick fetched by Older,
        else the oldest tick among its lines, else the start of the window."""
        fetched_oldest = self._fetched_oldest_tick.get(log_id)
        if fetched_oldest is not None:
            return fetched_oldest
        entries = self._log_payloads[log_id]
        if entries:
            return min(e["tick"] for e in entries)
        base = (self._last_committed_tick if self._last_committed_tick is not None
                else self._current_tick)
        return max(0, base - self.history_ticks + 1)

    def _retained_from_estimate(self) -> int | None:
        """The lowest tick the server still retains: what its last history
        response said, moved forward by its retention depth as ticks commit
        (spec 52 §History store: records of ticks <= T - max are removed)."""
        known = self._retained_from_tick
        if self._history_max_ticks is not None and self._last_committed_tick is not None:
            estimate = max(0, self._last_committed_tick - self._history_max_ticks + 1)
            known = estimate if known is None else max(known, estimate)
        return known

    def _older_state(self, log_id: str) -> tuple[bool, str]:
        """Whether Older is enabled for a section and the note shown beside
        it: the reason when disabled (criterion 12), else the block it fetches."""
        fetched = self._fetched_lines.get(log_id, 0)
        held = f" · holding {fetched} older lines" if fetched else ""
        if self._last_snapshot is None:
            return False, "Older: not connected" + held
        if log_id in self._older_busy:
            return False, "Older: fetching…" + held
        if len(self._log_payloads[log_id]) >= self.history_max_lines:
            return False, (f"Older disabled: line cap {self.history_max_lines} reached · "
                           "Live returns to the window" + held)
        oldest = self._oldest_held_tick(log_id)
        if oldest <= 0:
            return False, "Older disabled: tick 0 is held, nothing older exists" + held
        retained = self._retained_from_estimate()
        if retained is not None and oldest <= retained:
            return False, (f"Older disabled: the server retains nothing before tick "
                           f"{retained}" + held)
        return True, (f"Older fetches ticks {max(0, oldest - self.history_ticks)}–{oldest - 1}"
                      + held)

    def _refresh_history_controls(self) -> None:
        for log_id in self.LOG_IDS:
            try:
                older = self.query_one(f"#older-{log_id}", Button)
                note = self.query_one(f"#hnote-{log_id}", Static)
            except Exception:
                continue
            enabled, reason = self._older_state(log_id)
            older.disabled = not enabled
            note.update(Text(reason))

    def _request_older(self, log_id: str) -> None:
        if log_id in self._older_busy:
            return
        enabled, reason = self._older_state(log_id)
        if not enabled:
            self._log_line(f"[dim]Older[/] ({_e(SECTION_NAMES.get(log_id, log_id))}) "
                           f"not available: {_e(reason)}")
            return
        self._older_busy.add(log_id)
        self._refresh_history_controls()
        self.run_worker(self._fetch_older(log_id), exclusive=False, name=f"older-{log_id}")

    async def _fetch_older(self, log_id: str) -> None:
        """Spec 60 §Stage 3, Older: fetch the block of N ticks before the
        section's oldest held tick, with that section's event names only, and
        place it above the existing lines."""
        section = SECTION_NAMES.get(log_id, log_id)
        try:
            oldest = self._oldest_held_tick(log_id)
            to_tick = oldest - 1
            from_tick = max(0, oldest - self.history_ticks)
            generation = self._last_world_generation
            try:
                page = await self._fetch_history(from_tick=from_tick, to_tick=to_tick,
                                                 events=SECTION_EVENTS[log_id],
                                                 expect_generation=generation)
            except _GenerationMismatch as exc:
                self._log_line(
                    f"[yellow]Older[/] ({_e(section)}) discarded: the response is for world "
                    f"generation {_e(exc.got)}, the snapshot for {_e(exc.expected)}; "
                    "reading the snapshot again")
                await self._refresh_snapshot()
                return
            except Exception as exc:
                self._log_line(f"[red]Older failed[/] ({_e(section)}): {_e(exc)}")
                return
            if self._last_world_generation != generation:
                return  # the world changed while fetching: the block is stale
            self._note_retention(page)
            self._place_older_block(log_id, page, from_tick, to_tick)
        except Exception as exc:  # the worker must never take the app down
            self._log_line(f"[red]Older failed[/] ({_e(section)}): {_e(repr(exc))}")
        finally:
            self._older_busy.discard(log_id)
            self._refresh_history_controls()

    def _place_older_block(self, log_id: str, page: _HistoryPage,
                           from_tick: int, to_tick: int) -> None:
        section = SECTION_NAMES.get(log_id, log_id)
        try:
            log = self.query_one(f"#{log_id}", SelectableRichLog)
        except Exception:
            return
        block: list[tuple[dict, str]] = []
        for rec in page.records:
            data = rec.get("data")
            if not isinstance(data, dict):
                data = {}
            event_type = str(rec.get("event") or "")
            fmt = self._format_event_line(event_type, data)
            if fmt is None or fmt[0] != log_id:
                continue
            tick = rec.get("tick_id")
            if not (isinstance(tick, int) and not isinstance(tick, bool)):
                tick = self._entry_tick(data)
            seq = rec.get("seq")
            block.append(({"event": event_type, "data": data, "tick": tick,
                           "seq": seq if isinstance(seq, int) else None}, fmt[1]))
        # Whatever the block holds, the section has now looked back to from_tick.
        self._fetched_oldest_tick[log_id] = from_tick
        if not block:
            self._log_line(f"[dim]Older[/] ({_e(section)}): no events of this section in "
                           f"ticks {from_tick}–{to_tick}")
            return
        entries = self._log_payloads[log_id]
        room = self.history_max_lines - len(entries)
        if room <= 0:
            self._log_line(f"[dim]Older[/] ({_e(section)}): line cap "
                           f"{self.history_max_lines} reached; nothing placed")
            return
        if len(block) > room:
            # The cap takes the oldest lines first (spec 60 §Line cap): the
            # block's own oldest lines are the ones left out.
            block = block[-room:]
        for _entry, markup in block:
            log.write(f"[dim]{self._ts()}[/] {markup}", scroll_end=False)
        entries[0:0] = [entry for entry, _markup in block]
        log.move_tail_to_front(len(block))
        self._fetched_lines[log_id] = self._fetched_lines.get(log_id, 0) + len(block)
        try:
            log.scroll_home(animate=False)
        except Exception:
            pass
        self._log_line(f"[cyan]Older[/] ({_e(section)}): {len(block)} lines of ticks "
                       f"{from_tick}–{to_tick} placed above the window")

    def _return_live(self, log_id: str) -> None:
        """Spec 60 §Stage 3, Live: drop what Older fetched and return the
        section to the window."""
        fetched = self._fetched_lines.get(log_id, 0)
        if fetched:
            self._drop_log_lines(log_id, fetched)
        self._fetched_lines[log_id] = 0
        self._fetched_oldest_tick[log_id] = None
        if self._last_committed_tick is not None:
            self._trim_log(log_id, self._last_committed_tick - self.history_ticks)
        try:
            self.query_one(f"#{log_id}", SelectableRichLog).scroll_end(animate=False)
        except Exception:
            pass
        self._refresh_history_controls()

    # ------------------------------------------------------------------ helpers

    # Numeric presentation helpers (spec 60 §Numeric presentation rule).
    # Counts display as integers; amounts at configured decimal scale.
    @staticmethod
    def _fmt_count(value) -> str:
        try:
            return f"{int(value):,}"
        except (TypeError, ValueError):
            return str(value)

    def _fmt_amount(self, value) -> str:
        """Render an amount payload.

        v2 mode: server emits {"amount": "...", "currency": "USD"} per
        spec 40 §money + critical contract decision #1 (no scalar fallback).
        Render as `12.34 USD`. v0 mode: scalar float, render with the
        configured decimal scale.
        """
        if isinstance(value, dict) and "amount" in value:
            ccy = value.get("currency", "")
            try:
                amt = f"{float(value['amount']):,.{self._amount_scale_dp}f}"
            except (TypeError, ValueError):
                amt = str(value["amount"])
            return _e(f"{amt} {ccy}".rstrip())
        try:
            return f"{float(value):,.{self._amount_scale_dp}f}"
        except (TypeError, ValueError):
            return _e(value)

    @staticmethod
    def _format_ms(ms: float) -> str:
        if ms <= 0:
            return "0s"
        if ms < 1:
            return f"{ms * 1000:.0f}µs"
        if ms < 60_000:
            return f"{ms / 1000:.1f}s"
        m = int(ms // 60_000)
        s = int((ms % 60_000) // 1000)
        return f"{m}:{s:02d}"

    @staticmethod
    def _ts() -> str:
        return datetime.now().strftime("%H:%M:%S.%f")[:-3]

    # ------------------------------------------------------------------ windowed logs (spec 60 §TUI history window)

    def _entry_tick(self, data: dict | None) -> int:
        """The tick a line belongs to: its payload's tick_id, else the tick
        that was current when it was written."""
        if isinstance(data, dict):
            tick = data.get("tick_id")
            if isinstance(tick, int) and not isinstance(tick, bool):
                return tick
        return self._current_tick

    def _write_log(self, log_id: str, markup: str,
                   event: str | None = None, data: dict | None = None, *,
                   seq: int | None = None, tick: int | None = None) -> None:
        """Write one line to a windowed log and record its payload entry in
        lock-step. A stream event line carries the event name, payload and
        `seq`; a client notice carries the plain line text. A filled record
        passes the server's record tick. Enforces the line cap."""
        entries = self._log_payloads[log_id]
        line = f"[dim]{self._ts()}[/] {markup}"
        if event is not None:
            entry = {"event": event, "data": data if data is not None else {},
                     "tick": tick if tick is not None else self._entry_tick(data),
                     "seq": seq}
        else:
            entry = {"event": None, "text": Text.from_markup(line).plain,
                     "tick": self._current_tick, "seq": None}
        entries.append(entry)
        try:
            log = self.query_one(f"#{log_id}", SelectableRichLog)
        except Exception:
            # No widget (early mount): keep the entries aligned with nothing.
            entries.pop()
            return
        log.write(line)
        excess = len(entries) - self.history_max_lines
        if excess > 0:
            self._drop_log_lines(log_id, excess)

    def _drop_log_lines(self, log_id: str, count: int) -> None:
        """Drop the oldest `count` lines of a log and their payload entries.
        The payloads move first so the cursor shift the widget performs reads
        the right entry (spec 60 §Selection follows the line)."""
        if count <= 0:
            return
        entries = self._log_payloads[log_id]
        count = min(count, len(entries))
        del entries[:count]
        # Fetched (Older) lines sit at the top, so the oldest lines dropped by
        # the cap come out of them first (spec 60 §Stage 3).
        fetched = self._fetched_lines.get(log_id, 0)
        if fetched:
            self._fetched_lines[log_id] = max(0, fetched - count)
        try:
            log = self.query_one(f"#{log_id}", SelectableRichLog)
        except Exception:
            return
        log.drop_oldest(count)

    def _trim_log(self, log_id: str, cutoff: int) -> None:
        entries = self._log_payloads[log_id]
        n = 0
        while n < len(entries) and entries[n]["tick"] <= cutoff:
            n += 1
        if n:
            self._drop_log_lines(log_id, n)

    def _trim_history(self, committed_tick: int) -> None:
        """Spec 60 §Window: when tick T commits, drop every windowed entry of
        a tick <= T - N. Open obligations and unread messages are exempt, and
        so is a section holding blocks fetched by Older (spec 60 §Stage 3:
        the tick window does not trim it; the line cap does)."""
        cutoff = committed_tick - self.history_ticks
        for log_id in self.LOG_IDS:
            if self._fetched_lines.get(log_id, 0) > 0:
                continue
            self._trim_log(log_id, cutoff)
        # Closed obligations belong to the tick that closed them.
        dropped_invoice = False
        for inv_id, closed_tick in list(self._invoice_closed_tick.items()):
            if closed_tick <= cutoff:
                self._invoices.pop(inv_id, None)
                self._resolutions.pop(inv_id, None)
                del self._invoice_closed_tick[inv_id]
                dropped_invoice = True
                if (self._obligations_selected_entity is not None
                        and self._obligations_selected_entity[1] == inv_id):
                    self._obligations_selected_entity = None
        if dropped_invoice:
            self._dirty.add("obligations")
        # Read messages belong to the tick they arrived in.
        kept = [m for m in self._messages
                if not (m.get("read") and m.get("_tick", 0) <= cutoff)]
        if len(kept) != len(self._messages):
            self._messages = kept
            self._dirty.add("messages")
            if self._messages_selected_id is not None and not any(
                    m.get("message_id") == self._messages_selected_id for m in kept):
                self._messages_selected_id = None

    def _log_line(self, markup: str, event: str | None = None,
                  data: dict | None = None) -> None:
        self._write_log("event-log", markup, event, data)

    def _log_pipeline(self, markup: str, event: str, data: dict) -> None:
        self._write_log("pipeline-log", markup, event, data)

    def _log_books(self, markup: str, event: str, data: dict) -> None:
        self._write_log("books-log", markup, event, data)

    def _log_accounts(self, markup: str, event: str, data: dict) -> None:
        self._write_log("accounts-log", markup, event, data)

    def _set_banner(self, message: str) -> None:
        try:
            self.query_one("#banner", Banner).message = message
        except Exception:
            pass

    def _update_countdown(self) -> None:
        try:
            status = self.query_one("#status", StatusBar)
        except Exception:
            return

        # Spec 60 §Text client reconnect: status shows that an attempt is
        # in progress while the Reconnect button is disabled.
        if self._connecting:
            status.countdown = "Connecting…"
            return

        if self._offline:
            status.countdown = ""
            return

        # Reconnect countdown takes priority when stream is down
        if self._reconnect_deadline is not None:
            remaining_s = max(0.0, self._reconnect_deadline - time.monotonic())
            status.countdown = f"Reconnect in: {self._format_ms(remaining_s * 1000)}"
            return

        if status.run_mode == "paused":
            status.countdown = ""
            return

        now = time.monotonic()
        # Single-budget tick timing (spec 12/52/60): intake phase shows time to
        # intake close; processing phase shows remaining processing-slice time
        # within the SAME tick (not a new full-tick countdown).
        if self._in_intake and self._intake_countdown_start is not None and self._intake_countdown_ms > 0:
            elapsed_ms = (now - self._intake_countdown_start) * 1000
            remaining_ms = max(0.0, self._intake_countdown_ms - elapsed_ms)
            status.countdown = f"Intake closes: {self._format_ms(remaining_ms)}"
        elif not self._in_intake and self._tick_committed_at is not None and self._inter_tick_wait_ms > 0:
            elapsed_ms = (now - self._tick_committed_at) * 1000
            remaining_ms = max(0.0, self._inter_tick_wait_ms - elapsed_ms)
            status.countdown = f"Processing: {self._format_ms(remaining_ms)}" if remaining_ms > 0 else ""
        else:
            status.countdown = ""

    # ------------------------------------------------------------------ event dispatch

    def on_server_event(self, envelope: dict) -> None:
        """A live stream envelope. While the window is being filled from the
        server, live envelopes wait in order (spec 60 §Stage 3, "Fill on
        connect": the fill is shown before live events); `_end_fill` applies
        each of them once."""
        if self._buffering:
            self._live_buffer.append(envelope)
            return
        self._apply_envelope(envelope, live=True)

    def _format_event_line(self, event_type: str, data: dict) -> tuple[str, str] | None:
        """The list a stream event is written to and its line markup, from
        the payload alone, so a live event, a filled record and an Older
        record render the same line (spec 60 §Stage 3). None when the event
        writes no line. Payload text is escaped (spec 60 §Literal text)."""
        if event_type == "state_snapshot":
            return None
        if event_type == "tick_committed":
            tick = data.get("tick_id", "?")
            sim_date = data.get("simulation_date")
            date_str = f" [{_e(sim_date)}]" if sim_date else ""
            wait_ms = data.get("inter_tick_wait_ms", 0)
            try:
                wait_ms = int(wait_ms)
            except (TypeError, ValueError):
                wait_ms = 0
            return "event-log", (
                f"[cyan]tick_committed[/] T{_e(tick)}{date_str} "
                f"ob_acc={self._fmt_count(data.get('onboard_accepted', 0))} "
                f"tx_ok={self._fmt_count(data.get('transact_succeeded', 0))} "
                f"amt={self._fmt_amount(data.get('transact_amount', 0))} "
                + (f"income={self._fmt_amount(data.get('income_amount', 0))} "
                   f"loaded={self._fmt_amount(data.get('loaded_amount', 0))} "
                   f"withdrawn={self._fmt_amount(data.get('withdrawn_amount', 0))} "
                   if "income_amount" in data else "")
                + (f"absorbed={self._fmt_count(data.get('absorbed_txn_count', 0))}/"
                   f"{self._fmt_amount(data.get('absorbed_amount', 0))} "
                   if "absorbed_amount" in data else "")
                + f"proc_remaining={self._format_ms(wait_ms)}"
            )
        if event_type == "tick_intake_window_opened":
            return "event-log", f"[dim]intake_opened[/] T{_e(data.get('tick_id'))}"
        if event_type == "tick_intake_window_closed":
            return "event-log", f"[dim]intake_closed[/] T{_e(data.get('tick_id'))}"
        if event_type == "pause_requested":
            return "event-log", (f"[yellow]pause_requested[/] T{_e(data.get('tick_id'))} "
                                 f"(pause_after_commit)")
        if event_type == "pause_cancelled":
            # ADR 0004 §5: the pause-pending presentation leaves on the event.
            return "event-log", (f"[green]pause_cancelled[/] T{_e(data.get('tick_id'))} "
                                 f"(resumed continuous play)")
        if event_type == "command_ack":
            cid = str(data.get("command_id", ""))[:8]
            accepted = data.get("accepted")
            color = "green" if accepted else "red"
            reason = data.get("rejection_reason")
            return "event-log", (
                f"[{color}]command_ack[/] {_e(cid)}... accepted={_e(accepted)} "
                f"target_tick={_e(data.get('target_tick'))}"
                + (f" reason={_e(reason)}" if reason else ""))
        if event_type == "action_outcome":
            atype = data.get("action_type")
            s = data.get("status")
            color = "green" if s in ("accepted", "success") else "yellow"
            if atype == "Onboard":
                detail = f"acc={self._fmt_count(data.get('accepted_pop_count', 0))}"
            else:
                detail = (
                    f"txn={self._fmt_count(data.get('successful_txn_count', 0))} "
                    f"amt={self._fmt_amount(data.get('successful_total_amount', 0))}")
            # Spec 60 §View A additions, Stage 5: a Load line names the funding
            # rail it is addressed to; a spend line shows its need.
            kind = data.get("intent_kind") or atype
            target = (f" at={_e(data.get('vendor_id'))}/{_e(data.get('product_id'))}"
                      if data.get("product_id") else "")
            need = (f" need={_e(data.get('category'))}/{_e(data.get('presence'))}/"
                    f"{_e(data.get('geography'))}"
                    if data.get("category") else "")
            return "event-log", (
                f"[{color}]{_e(kind)}[/] T{_e(data.get('tick_id'))} "
                f"pop={_e(data.get('pop_id'))}{target}{need} {detail} "
                f"{_e('[' + str(data.get('reason_code')) + ']')}")
        if event_type == "tick_user_inputs_processed":
            n = data.get("command_count", 0)
            if not n:
                return None
            return "event-log", (f"[magenta]inputs_processed[/] T{_e(data.get('tick_id'))} "
                                 f"commands={_e(n)}")
        # ---- Pipeline tab events (spec 52 §Pipeline observability) ----
        if event_type == "transaction_intent_event":
            stage = data.get("intent_stage", "routed_outgoing")
            root = data.get("root_intent_id", data.get("intent_id"))
            # Spec 52 §Stage 2: message kind (financial / authorization /
            # clearing) tells a purchase authorization from its clearing.
            kind = data.get("message_kind")
            kind_tag = f" kind={_e(kind)}" if kind else ""
            # Spec 60 §View A additions, Stage 5: a spend line shows category,
            # presence and geography, and the MCC once the channel has coded it.
            if data.get("category"):
                kind_tag += (f" need={_e(data.get('category'))}/{_e(data.get('presence'))}/"
                             f"{_e(data.get('geography'))}")
            if data.get("mcc"):
                kind_tag += f" mcc={_e(data.get('mcc'))} 3ds={_e(data.get('threeds_rate'))}"
            # Spec 33 §Transaction-intent log visibility: show original_incoming
            # and routed_outgoing distinctly, with shared root_intent_id column.
            if stage == "original_incoming":
                return "pipeline-log", (
                    f"[bold cyan]intent\\[original][/] T{_e(data.get('tick_id'))} "
                    f"prof={_e(data.get('pipeline_profile_id'))} "
                    f"id={_e(data.get('intent_id'))}{kind_tag} root={_e(root)} "
                    f"src={_e(data.get('product_id'))} "
                    f"n={_e(data.get('txn_count'))} amt={self._fmt_amount(data.get('amount'))}")
            status_s = data.get("status", "executed")
            reason = data.get("reason_code", "OK")
            color = "cyan" if status_s == "executed" else "red"
            return "pipeline-log", (
                f"[{color}]intent\\[routed/{_e(status_s)}][/] T{_e(data.get('tick_id'))} "
                f"prof={_e(data.get('pipeline_profile_id'))} "
                f"id={_e(data.get('intent_id'))}{kind_tag} root={_e(root)} "
                f"src={_e(data.get('product_id'))} -> {_e(data.get('destination_role'))} "
                f"({_e(data.get('destination_product_id'))}) "
                f"n={_e(data.get('txn_count'))} amt={self._fmt_amount(data.get('amount'))} "
                f"vd={_e(data.get('value_date_policy'))}={_e(data.get('resolved_value_date'))} "
                f"reason={_e(reason)}")
        if event_type == "fee_accrual_event":
            return "pipeline-log", (
                f"[yellow]fee[/] T{_e(data.get('tick_id'))} prof={_e(data.get('pipeline_profile_id'))} "
                f"id={_e(data.get('fee_id'))} trig={_e(data.get('trigger_id'))} "
                f"prod={_e(data.get('product_id'))} bene={_e(data.get('beneficiary_role'))}/"
                f"{_e(data.get('beneficiary_product_id'))} "
                f"fixed={self._fmt_amount(data.get('fixed_component'))} "
                f"pct={self._fmt_amount(data.get('percent_component'))} "
                f"total={self._fmt_amount(data.get('fee_amount'))} "
                f"due={_e(data.get('settlement_due_date'))} status={_e(data.get('status'))}")
        if event_type == "value_transfer_event":
            # Spec 60 §View D — Accounts: value-container movements.
            # Spec 52 §Money storage: a backing-cash movement names only the
            # side whose cash moved; the other side is null and shown as `-`.
            src, dst = data.get("source_container_path"), data.get("destination_container_path")
            return "accounts-log", (
                f"[green]xfer[/] T{_e(data.get('tick_id'))} prof={_e(data.get('pipeline_profile_id'))} "
                f"id={_e(data.get('transfer_id'))} trig={_e(data.get('trigger_id'))} "
                f"{_e(src) if src is not None else '-'} -> "
                f"{_e(dst) if dst is not None else '-'} "
                f"amt={self._fmt_amount(data.get('amount'))} status={_e(data.get('status'))}")
        if event_type == "invoice_transaction_event":
            return "pipeline-log", (
                f"[bold yellow]invoice[/] T{_e(data.get('tick_id'))} "
                f"date={_e(data.get('simulation_date'))} "
                f"id={_e(data.get('invoice_id'))} category={_e(data.get('invoice_category', 'fee'))} "
                f"amt={self._fmt_amount(data.get('amount'))} "
                f"payable={_e(data.get('payable', True))} status={_e(data.get('status'))}")
        # ---- Books tab events (spec 60 §View C — ledger hierarchy) ----
        if event_type == "posting_entry_event":
            return "books-log", (
                f"[cyan]post[/] T{_e(data.get('tick_id'))} prof={_e(data.get('pipeline_profile_id'))} "
                f"id={_e(data.get('posting_id'))} trig={_e(data.get('trigger_id'))} "
                f"{_e(data.get('source_ledger_path'))} -> {_e(data.get('destination_ledger_path'))} "
                f"amt={self._fmt_amount(data.get('amount'))} "
                f"vd={_e(data.get('value_date_policy'))}={_e(data.get('resolved_value_date'))}")
        if event_type == "settlement_resolution_event":
            return "books-log", (
                f"[bold green]settle[/] T{_e(data.get('tick_id'))} inv={_e(data.get('invoice_id'))} "
                f"category={_e(data.get('invoice_category', 'fee'))} "
                f"mode={_e(data.get('mode'))} "
                f"settled={self._fmt_amount(data.get('settled_amount'))} "
                f"residual={self._fmt_amount(data.get('residual_amount'))} "
                f"final={_e(data.get('final_status'))}")
        if event_type == "settlement_demand_event":
            return "pipeline-log", (
                f"[magenta]demand[/] T{_e(data.get('tick_id'))} {_e(data.get('settlement_demand_id'))} "
                f"{_e(data.get('creditor_agent_id'))} <- {_e(data.get('debtor_agent_id'))} "
                f"amt={self._fmt_amount(data.get('amount'))}")
        if event_type == "operator_message_event":
            severity = data.get("severity", "info")
            color = {"info": "cyan", "warning": "yellow", "critical": "red"}.get(severity, "cyan")
            return "event-log", (
                f"[{color}]msg/{_e(severity)}[/] {_e(data.get('message_type'))} "
                f"agent={_e(data.get('agent_id'))} entity="
                f"{_e(data.get('invoice_id') or data.get('settlement_demand_id') or '-')}")
        if event_type == "operator_action_ack_event":
            return "event-log", (
                f"[cyan]action_ack[/] {_e(data.get('action'))} "
                f"{_e(data.get('entity_type'))}={_e(data.get('entity_id'))} "
                f"accepted={_e(data.get('accepted'))}")
        if event_type == "world_restarting":
            return "event-log", (f"[magenta]world_restarting[/] gen={_e(data.get('world_generation'))} "
                                 f"reason={_e(data.get('reason', 'unknown'))}")
        if event_type == "world_restarted":
            return "event-log", (f"[green]world_restarted[/] gen={_e(data.get('world_generation'))} "
                                 f"tick={_e(data.get('tick_id'))}")
        if event_type == "world_restart_failed":
            return "event-log", (
                f"[red]world_restart_failed[/] gen={_e(data.get('world_generation'))} "
                f"codes={_e(data.get('error_codes', []))} "
                f"reason={_e(data.get('rejection_reason', 'unknown'))}")
        if event_type == "speed_changed":
            new_speed = float(data.get("speed_multiplier", 1.0))
            prev = float(data.get("previous_multiplier", new_speed))
            return "event-log", (
                f"[cyan]speed_changed[/] {prev:g}× → {new_speed:g}× "
                f"(intake={self._format_ms(int(data.get('effective_intake_window_ms', 0)))}, "
                f"tick={self._format_ms(int(data.get('effective_tick_wall_clock_base_ms', 0)))})")
        if event_type == "server_shutdown":
            return "event-log", (
                f"[yellow]server_shutdown[/] reason={_e(data.get('reason', 'unknown'))} "
                f"grace={self._format_ms(data.get('grace_period_ms', 0))} "
                f"reconnect_after={self._format_ms(data.get('reconnect_after_ms', 2000))} "
                f"will_restart={bool(data.get('will_restart', False))}")
        # Unknown or new event: still shown in the Logs section with its
        # payload reachable from the detail pane.
        return "event-log", f"[dim]{_e(event_type or 'event')}[/]"

    def _apply_envelope(self, envelope: dict, *, live: bool,
                        record_tick: int | None = None) -> None:
        """Apply one envelope: the state it carries, then its line. `live`
        is False for a record filled from history: the line and the state
        the line carries (closed obligations of the window, unread messages)
        are applied; run mode, intake flags, countdowns, the banner, speed
        and the ack label are not, because they describe the server now and
        the snapshot already told the client that."""
        event_type = envelope.get("event", "")
        data = envelope.get("data", {})
        if not isinstance(data, dict):
            data = {}
        seq = envelope.get("seq")
        if not (isinstance(seq, int) and not isinstance(seq, bool)):
            seq = None

        if event_type == "state_snapshot":
            self._apply_snapshot(data)
            return

        status = self.query_one("#status", StatusBar)
        tick_in_payload = data.get("tick_id")
        if not (isinstance(tick_in_payload, int) and not isinstance(tick_in_payload, bool)):
            tick_in_payload = None
        if (live and tick_in_payload is not None
                and event_type in ("tick_intake_window_opened", "tick_committed")):
            self._current_tick = tick_in_payload

        # ---- state the event carries, before its line
        if event_type == "tick_committed":
            if live:
                self._in_intake = False
                self._tick_committed_at = time.monotonic()
                self._inter_tick_wait_ms = int(data.get("inter_tick_wait_ms", 0))
                sim_date = data.get("simulation_date")
                if sim_date:
                    # Roll forward the date display on tick commit so the
                    # status bar doesn't lag a tick behind.
                    status.simulation_date = sim_date
            if tick_in_payload is not None:
                if (self._last_committed_tick is None
                        or tick_in_payload >= self._last_committed_tick):
                    self._last_committed_tick = tick_in_payload
                    self._last_tick_summary = data
            elif live:
                self._last_tick_summary = data
        elif event_type == "tick_intake_window_opened":
            if live:
                self._in_intake = True
                self._intake_countdown_start = time.monotonic()
                if "intake_window_ms" in data:
                    self._intake_countdown_ms = data["intake_window_ms"]
                status.intake_open = True
                # If a snapshot hasn't landed yet after a fresh resume, the
                # run_mode could still be stale. The engine is clearly running
                # if it is opening intake windows.
                if status.run_mode in ("paused", "idle"):
                    status.run_mode = "running"
        elif event_type == "tick_intake_window_closed":
            if live:
                self._in_intake = False
                status.intake_open = False
        elif event_type == "pause_requested":
            if live:
                status.run_mode = "pause_pending"
        elif event_type == "pause_cancelled":
            if live:
                status.run_mode = "running"
        elif event_type == "command_ack":
            if live:
                # Guard the update so a missing/mismatched widget never raises
                # back into _sse_worker (which would mis-surface as a red
                # "SSE error: ..." line per spec 52 §Shutdown).
                try:
                    self.query_one("#ack-label", Static).update(
                        f"ACK: {'OK' if data.get('accepted') else 'REJECTED'} "
                        f"T{_e(data.get('target_tick'))}")
                except Exception:
                    pass
        elif event_type == "invoice_transaction_event":
            inv_id = data.get("invoice_id")
            if inv_id is not None:
                self._invoices[inv_id] = data
                if seq is not None:
                    self._invoice_seq[inv_id] = seq
                else:
                    self._invoice_seq.pop(inv_id, None)
                if not data.get("payable", True):
                    # Spec 60 §Open obligation: a non-payable invoice is closed
                    # at its issue tick.
                    self._invoice_closed_tick[inv_id] = (
                        record_tick if record_tick is not None else self._entry_tick(data))
                elif inv_id in self._resolutions and \
                        self._resolutions[inv_id].get("final_status") == "paid":
                    self._invoice_closed_tick[inv_id] = self._entry_tick(self._resolutions[inv_id])
                else:
                    self._invoice_closed_tick.pop(inv_id, None)
        elif event_type == "settlement_resolution_event":
            inv_id = data.get("invoice_id")
            if inv_id is not None:
                self._resolutions[inv_id] = data
                if data.get("final_status") == "paid":
                    # Spec 60 §Open obligation: closed by the paid settlement,
                    # at that settlement's tick.
                    self._invoice_closed_tick[inv_id] = (
                        record_tick if record_tick is not None else self._entry_tick(data))
                    self._on_hold.pop(inv_id, None)
        elif event_type == "operator_message_event":
            msg = dict(data)
            # Spec 60 §Stage 3: messages filled from history are unread too.
            msg.setdefault("read", False)
            msg["_tick"] = record_tick if record_tick is not None else self._entry_tick(data)
            self._messages.append(msg)
            # Spec 60 §Unread message: never dropped by the window, bounded by
            # the line cap only, oldest first.
            excess = len(self._messages) - self.history_max_lines
            if excess > 0:
                dropped = self._messages[:excess]
                del self._messages[:excess]
                if self._messages_selected_id is not None and any(
                        m.get("message_id") == self._messages_selected_id for m in dropped):
                    self._messages_selected_id = None
        elif event_type == "operator_action_ack_event":
            # An accepted hold or release moves the held flag at once; the
            # snapshot's `on_hold` confirms it on the next tick.
            if data.get("accepted") and data.get("action") in ("hold", "release_hold"):
                target = data.get("target_invoice_id") or data.get("entity_id")
                if target is not None:
                    self._on_hold[target] = data.get("action") == "hold"
        elif event_type == "world_restarting":
            if live:
                self._set_banner(f"⟳  World restarting (generation {data.get('world_generation')}, "
                                 f"reason: {data.get('reason', 'unknown')})...")
                status.run_mode = "restarting"
        elif event_type == "world_restarted":
            if live:
                self._set_banner("")
                # Full reset — drop ALL accumulated state (counters, logs,
                # queues, detail panes) so the new world doesn't carry stale
                # data forward.
                self._reset_world_state(reason=f"world_restarted gen={data.get('world_generation')}")
        elif event_type == "world_restart_failed":
            if live:
                self._set_banner("")
        elif event_type == "speed_changed":
            if live:
                # Spec 51/52: server-authoritative speed update. Refresh local
                # state + button label; tick_committed's inter_tick_wait_ms is
                # already speed-adjusted on the next emission so countdown math
                # needs no changes here.
                self._speed_multiplier = float(data.get("speed_multiplier", 1.0))
                self._refresh_speed_button()
        elif event_type == "server_shutdown":
            if live:
                self._server_shutdown_received = True
                reason = data.get("reason", "unknown")
                reconnect_ms = data.get("reconnect_after_ms", 2000)
                will_restart = bool(data.get("will_restart", False))
                self._reconnect_after_ms = reconnect_ms
                self._server_will_restart = will_restart
                status.run_mode = "shutting_down"
                self._set_banner(
                    f"⚠  Server shutdown: {reason}. "
                    f"will_restart={will_restart}. "
                    f"Reconnect hint: {self._format_ms(reconnect_ms)}")

        # ---- the line (spec 60 §Selected-row detail: a Logs line that came
        # from a stream event shows the event name and every payload field)
        fmt = self._format_event_line(event_type, data)
        if fmt is not None:
            log_id, markup = fmt
            self._write_log(log_id, markup, event_type, data, seq=seq, tick=record_tick)
        if seq is not None:
            self._max_applied_seq = max(self._max_applied_seq, seq)

        # ---- after the line
        if event_type == "tick_committed":
            # Spec 60 §Window: when tick T commits, drop entries of ticks <= T - N.
            if tick_in_payload is not None:
                self._trim_history(tick_in_payload)
            self._refresh_history_controls()
        elif event_type in ("invoice_transaction_event", "settlement_resolution_event"):
            self._dirty.add("obligations")
        elif event_type == "operator_message_event":
            self._dirty.add("messages")
        elif event_type == "operator_action_ack_event":
            # Spec 60 §Once per tick: an operator action refreshes the
            # affected block at once.
            self._dirty.add("obligations")
            self._flush_dirty({"obligations"})
        elif event_type == "world_restarted":
            snap = data.get("snapshot")
            if snap:
                self._apply_snapshot(snap)

    # ------------------------------------------------------------------ snapshot

    def _apply_snapshot(self, snap: dict) -> None:
        # Detect server / world restart by comparing snapshot identity to the
        # last one we observed. Two distinct restart paths land here:
        #   1. In-process reload: world_generation increments while tick_id
        #      drops back to 0.
        #   2. Process restart (e.g., dev.py wrapper): the new server starts
        #      at world_generation=0 / tick_id=0 — so generation may match
        #      our last value but tick_id moved backwards.
        # Either signal triggers a full client-side reset BEFORE we ingest
        # the new snapshot, otherwise the rebuilt views would carry stale
        # invoices / messages / movement nets / log lines.
        new_gen = snap.get("world_generation", 0)
        new_tick = snap.get("tick_id", 0)
        gen_changed = (self._last_world_generation is not None
                        and new_gen != self._last_world_generation)
        tick_regressed = (self._last_tick_id is not None
                           and new_tick < self._last_tick_id)
        if gen_changed or tick_regressed:
            self._reset_world_state(
                reason=(f"snapshot mismatch: gen "
                        f"{self._last_world_generation}->{new_gen}, "
                        f"tick {self._last_tick_id}->{new_tick}")
            )
        self._last_world_generation = new_gen
        self._last_tick_id = new_tick
        if isinstance(new_tick, int) and not isinstance(new_tick, bool):
            self._current_tick = max(self._current_tick, new_tick)
        self._last_snapshot = snap

        status = self.query_one("#status", StatusBar)
        status.tick_id = new_tick
        status.run_mode = snap.get("run_mode", snap.get("engine_state", "idle"))
        status.intake_open = snap.get("intake_open", False)
        status.world_generation = new_gen
        # v2 foundations (spec 40): scenario time + currency context.
        status.simulation_date = snap.get("simulation_date") or ""
        status.default_currency = snap.get("default_currency") or ""

        cfg = snap.get("config", {})
        self._apply_history_settings(cfg)
        if "intake_window_ms" in cfg:
            # Only seed the total if we're not already tracking a live countdown
            if self._intake_countdown_ms == 0:
                self._intake_countdown_ms = cfg["intake_window_ms"]
        if "amount_scale_dp" in cfg:
            self._amount_scale_dp = int(cfg["amount_scale_dp"])
        # Note: tick_wall_clock_base_ms in snapshot is informational only; the
        # TUI's "next tick" countdown uses inter_tick_wait_ms from tick_committed.

        # Speed pacing (spec 51/52). Snapshot carries server-authoritative
        # multiplier + effective durations — sync local state + button label.
        if "speed_multiplier" in snap:
            self._speed_multiplier = float(snap["speed_multiplier"])
            self._refresh_speed_button()

        mal = snap.get("mal") or {}
        self._mal_id = mal.get("mal_id") if mal else None

        # Spec 52 §Container balance visibility contract + spec 60 §View D:
        # ingest authoritative container balances; Accounts is re-rendered
        # below so `current_balance` is presented separately from movement net.
        containers = snap.get("containers", [])
        if containers:
            new_balances: dict[ContainerRowKey, dict] = {}
            for c in containers:
                # A `{ctx.holder}` container has one row per holder and, at a
                # custodian, per the holder's claim_ref (spec 52 §Money storage).
                key = (c["product_id"], c["container_ref"], c["holder_id"], c["claim_ref"])
                new_balances[key] = c
            self._container_balances = new_balances

        # Spec 60 §Stage 3, "State from the snapshot": Books totals from
        # `ledgers[]`, Accounts movement totals from `containers[]`, open
        # obligations from `obligations[]`. The client accumulates none of
        # them from events any more.
        ledgers = snap.get("ledgers")
        if isinstance(ledgers, list):
            books: dict[str, dict] = {}
            for row in ledgers:
                if not isinstance(row, dict):
                    continue
                product = str(row.get("product_id") or "(unknown)")
                path = str(row.get("path") or row.get("ledger_ref") or "")
                net, ccy = self._money_parts(row.get("net_amount"))
                books[f"{product}::{path}"] = {
                    "product_id": product, "ledger_ref": row.get("ledger_ref"), "path": path,
                    "currency": row.get("currency") or ccy, "net": net,
                    "n": self._int_or_zero(row.get("posting_count")),
                }
            self._books_by_path = books
        if isinstance(containers, list):
            movements: dict[str, dict] = {}
            for c in containers:
                if not isinstance(c, dict):
                    continue
                product = str(c.get("product_id") or "(unknown)")
                path = str(c.get("path") or c.get("container_ref") or "")
                net, ccy = self._money_parts(c["movement_net"])
                movements[f"{product}::{path}"] = {
                    "product_id": product, "container_ref": c.get("container_ref"),
                    "path": path, "currency": c.get("currency") or ccy, "net": net,
                    "n": self._int_or_zero(c["movement_count"]),
                }
            self._accounts_by_path = movements
        last_seq = snap.get("last_event_seq")
        if not (isinstance(last_seq, int) and not isinstance(last_seq, bool)):
            last_seq = None
        self._last_snapshot_seq = last_seq if last_seq is not None else 0
        obligations = snap.get("obligations")
        if isinstance(obligations, list):
            self._apply_snapshot_obligations(obligations, last_seq)

        # Agent-controls target list — rebuild from snapshot so reloads pick up
        # new vendor/product shape (spec 51 §Agent controls requires explicit target).
        self._refresh_agent_targets(snap)
        self._refresh_counterparties(snap)
        # v4 Obligations/Messages views reuse the same vendor roster.
        self._refresh_agent_selectors(snap)
        # Spec 60 §Scope selectors: built from the snapshot.
        self._refresh_scope_selects(snap)

        # Spec 60 §Once per tick: World blocks, the Books and Accounts
        # summaries and the Obligations and Messages lists are refreshed on
        # the post-commit snapshot.
        self._render_world_summary()
        self._render_world_agents()
        self._render_world_pops()
        self._render_books_tree()
        self._render_accounts_tree()
        self._dirty.discard("books")
        self._dirty.discard("accounts")
        self._refresh_obligations()
        self._refresh_messages()
        self._dirty.clear()
        self._refresh_history_controls()

    @staticmethod
    def _money_parts(value: Any) -> tuple[float, str | None]:
        """A money payload (`{amount, currency}`) or a bare number as
        (float, currency)."""
        if isinstance(value, dict):
            try:
                return float(value.get("amount", 0) or 0), value.get("currency")
            except (TypeError, ValueError):
                return 0.0, value.get("currency")
        try:
            return float(value or 0), None
        except (TypeError, ValueError):
            return 0.0, None

    @staticmethod
    def _int_or_zero(value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    def _apply_snapshot_obligations(self, obligations: list, last_seq: int | None) -> None:
        """Spec 60 §Stage 3: the Obligations list takes open obligations from
        `obligations[]`. Each row is the invoice payload with `on_hold` and
        `last_resolution`. An open invoice the snapshot does not list, and
        whose event the snapshot already reflects (`seq <= last_event_seq`,
        spec 52 §Client use of history), has been closed: it leaves unless a
        paid settlement of the window keeps it as a closed one. An invoice
        whose event is newer than the snapshot stays."""
        listed: set[str] = set()
        for row in obligations:
            if not isinstance(row, dict):
                continue
            inv_id = row.get("invoice_id")
            if inv_id is None:
                continue
            listed.add(inv_id)
            self._invoices[inv_id] = {k: v for k, v in row.items()
                                      if k not in ("on_hold", "last_resolution")}
            self._invoice_seq[inv_id] = 0
            self._invoice_closed_tick.pop(inv_id, None)
            self._on_hold[inv_id] = bool(row.get("on_hold"))
            resolution = row.get("last_resolution")
            if isinstance(resolution, dict):
                self._resolutions[inv_id] = resolution
        for inv_id in list(self._invoices):
            if inv_id in listed or inv_id in self._invoice_closed_tick:
                continue
            seq = self._invoice_seq.get(inv_id)
            if last_seq is None or seq is None or seq > last_seq:
                continue
            self._invoices.pop(inv_id, None)
            self._resolutions.pop(inv_id, None)
            self._invoice_seq.pop(inv_id, None)
            self._on_hold.pop(inv_id, None)
            if (self._obligations_selected_entity is not None
                    and self._obligations_selected_entity[1] == inv_id):
                self._obligations_selected_entity = None
        self._dirty.add("obligations")

    # ------------------------------------------------------------------ World sub-tabs (spec 60 §What each World sub-tab shows)

    def _mal_row(self, mal: dict) -> str:
        # Spec 60 §View A additions, Stage 4: the MAL (Market At Large) row is
        # shown apart from the vendor roster, with its absorbed spend. It has no
        # gates and no drill-down. Stage 5: the row no longer shows a population
        # share; MAL competes through share of wallet (shown per Pop) and holds
        # what it absorbed in its sink container.
        return (
            f"[bold]{_e(mal.get('mal_label', 'Market At Large'))}[/] "
            f"({_e(mal.get('mal_id', 'MAL'))})  "
            f"terminal sink, no gates  "
            f"absorbed={self._fmt_count(mal.get('absorbed_txn_count', 0))}/"
            f"{self._fmt_amount(mal.get('absorbed_amount', 0))}  "
            f"tick={self._fmt_count(mal.get('tick_absorbed_txn_count', 0))}/"
            f"{self._fmt_amount(mal.get('tick_absorbed_amount', 0))}  "
            f"sink_balance={self._fmt_amount(mal.get('container_balance', 0))}"
        )

    def _update_static(self, widget_id: str, markup_lines: list[str]) -> None:
        """Update a summary block from markup lines whose payload text has
        already been escaped; the widget receives a Text so nothing in it is
        re-parsed as markup."""
        try:
            widget = self.query_one(f"#{widget_id}", Static)
        except Exception:
            return
        widget.update(Text.from_markup("\n".join(markup_lines)))

    def _render_world_summary(self) -> None:
        snap = self._last_snapshot
        if snap is None:
            return
        lines: list[str] = []
        # Simulation context (spec 60 §View A).
        lines.append("[bold]Simulation context[/]")
        lines.append(
            f"  tick={_e(snap.get('tick_id', 0))}  date={_e(snap.get('simulation_date') or '-')}  "
            f"mode={_e(snap.get('run_mode', snap.get('engine_state', 'idle')))}  "
            f"speed={_e(snap.get('speed_multiplier', 1.0))}×  "
            f"currency={_e(snap.get('default_currency') or '-')}  "
            f"gen={_e(snap.get('world_generation', 0))}"
        )
        # World totals the snapshot supports.
        pops = snap.get("pops", {}) or {}
        vendors = snap.get("vendors", {}) or {}
        population = 0
        for pdata in pops.values():
            try:
                population += int(pdata.get("pop_count", 0))
            except (TypeError, ValueError):
                pass
        onboarded = 0
        for vdata in vendors.values():
            for pdata in (vdata.get("products", {}) or {}).values():
                try:
                    onboarded += int(pdata.get("onboarded_pop_count", 0))
                except (TypeError, ValueError):
                    pass
        lines.append("")
        lines.append("[bold]World totals[/]")
        lines.append(
            f"  vendors={self._fmt_count(len(vendors))}  pops={self._fmt_count(len(pops))}  "
            f"population={self._fmt_count(population)}  onboarded={self._fmt_count(onboarded)}"
        )
        tick = self._last_tick_summary
        if tick:
            line = (
                f"  tick T{_e(tick.get('tick_id', '?'))}: "
                f"onboard_accepted={self._fmt_count(tick.get('onboard_accepted', 0))}  "
                f"transact_succeeded={self._fmt_count(tick.get('transact_succeeded', 0))}  "
                f"transact_amount={self._fmt_amount(tick.get('transact_amount', 0))}"
            )
            if "income_amount" in tick:
                line += (
                    f"  income={self._fmt_amount(tick.get('income_amount', 0))}  "
                    f"loaded={self._fmt_amount(tick.get('loaded_amount', 0))}  "
                    f"withdrawn={self._fmt_amount(tick.get('withdrawn_amount', 0))}"
                )
            if "absorbed_amount" in tick:
                line += (
                    f"  absorbed={self._fmt_count(tick.get('absorbed_txn_count', 0))}/"
                    f"{self._fmt_amount(tick.get('absorbed_amount', 0))}"
                )
            lines.append(line)
        mal = snap.get("mal")
        if mal:
            lines.append("")
            lines.append(self._mal_row(mal))
        self._update_static("world-summary-info", lines)

    def _product_row(self, pdata: dict) -> str:
        ob_flag = "[green]Y[/]" if pdata.get("accepting_onboard") else "[red]N[/]"
        tx_flag = "[green]Y[/]" if pdata.get("accepting_transact") else "[red]N[/]"
        # Spec 60 §View A additions, Stage 2: authorized and cleared
        # totals side by side; channel rows show the message pattern
        # and open authorizations; instrument rows show the held amount.
        line = (
            f"  {_e(pdata.get('product_label', pdata.get('product_id', '?')))}  "
            f"ob={ob_flag} tx={tx_flag}  "
            f"onboarded={self._fmt_count(pdata.get('onboarded_pop_count', 0))}  "
            f"auth={self._fmt_count(pdata.get('authorized_transact_count', 0))}/"
            f"{self._fmt_amount(pdata.get('authorized_transact_amount', 0))}  "
            f"cleared={self._fmt_count(pdata.get('successful_transact_count', 0))}/"
            f"{self._fmt_amount(pdata.get('successful_transact_amount', 0))}"
        )
        if pdata.get("pipeline_profile_id"):
            line += f"  profile={_e(pdata['pipeline_profile_id'])}"
        if pdata.get("message_pattern"):
            line += (
                f"  pattern={_e(pdata['message_pattern'])}  "
                f"open_auth={self._fmt_count(pdata.get('open_authorization_count', 0))}/"
                f"{self._fmt_amount(pdata.get('open_authorization_amount', 0))}  "
                f"open_refund={self._fmt_count(pdata.get('open_refund_authorization_count', 0))}/"
                f"{self._fmt_amount(pdata.get('open_refund_authorization_amount', 0))}"
            )
        if "customer_balance_amount" in pdata:
            line += f"  customer_balance={self._fmt_amount(pdata['customer_balance_amount'])}"
        if "held_amount" in pdata:
            line += f"  held={self._fmt_amount(pdata['held_amount'])}"
        # Spec 52 §Non-payment consequences: counterparties whose gate is closed.
        if pdata.get("disabled_counterparties"):
            line += ("  [red]tx_disabled_for=" +
                     _e(",".join(str(c) for c in pdata["disabled_counterparties"])) + "[/]")
        return line

    def _render_world_agents(self) -> None:
        """World / Agents: the selected vendor's label, operational flag and
        product rows, or the MAL row. Never the other vendors."""
        snap = self._last_snapshot
        if snap is None:
            return
        selected = self._scope.get("world-agent")
        vendors = snap.get("vendors", {}) or {}
        lines: list[str] = []
        if selected is not None and self._mal_id is not None and selected == self._mal_id:
            mal = snap.get("mal") or {}
            lines.append(self._mal_row(mal))
        elif selected in vendors:
            vdata = vendors[selected]
            lines.append(
                f"[bold]{_e(vdata.get('vendor_label', selected))}[/] ({_e(selected)})  "
                f"operational={_e(vdata.get('operational'))}"
                + (f"  region={_e(vdata['region_id'])}" if vdata.get("region_id") else "")
            )
            for pid, pdata in (vdata.get("products", {}) or {}).items():
                lines.append(self._product_row(pdata))
            if not vdata.get("products"):
                lines.append("  (no products)")
        else:
            lines.append("No vendors")
        self._update_static("vendor-info", lines)

    def _render_world_pops(self) -> None:
        """World / Pops: the selected Pop with own funds, share of wallet and
        its instrument links."""
        snap = self._last_snapshot
        if snap is None:
            return
        selected = self._scope.get("world-pop")
        pops = snap.get("pops", {}) or {}
        lines: list[str] = []
        if selected in pops:
            pdata = pops[selected]
            head = (f"[bold]{_e(pdata.get('pop_label', selected))}[/] ({_e(selected)})  "
                    f"count={self._fmt_count(pdata.get('pop_count', 0))}")
            # Spec 60 §View A (ADR-0008): cash-in-hand, the claim at the
            # Pop's custodian, and own funds (their sum).
            bank = (f"@{_e(pdata['custodian_product_id'])}"
                    if pdata["custodian_product_id"] else "")
            head += (f"  cash_in_hand={self._fmt_amount(pdata['cash_in_hand'])}"
                     f"  bank_claim{bank}={self._fmt_amount(pdata['bank_claim'])}"
                     f"  own_funds={self._fmt_amount(pdata['own_funds'])}")
            # Spec 60 §View A additions, Stage 5: share of wallet for MAL.
            if "mal_wallet_share" in pdata:
                head += (f"  wallet={self._fmt_amount(pdata.get('wallet_funds_total', 0))}  "
                         f"mal_share={float(pdata['mal_wallet_share'] or 0.0) * 100:.1f}%")
            lines.append(head)
            for link in pdata.get("product_links", []) or []:
                if not link.get("known", True):
                    continue
                line = (f"  → {_e(link.get('vendor_id'))}/{_e(link.get('product_id'))}  "
                        f"onboarded={self._fmt_count(link.get('onboarded_count', 0))}")
                # Stage 5: active and dormant counts, share of wallet.
                if "active_count" in link:
                    line += (f"  active={self._fmt_count(link['active_count'])}  "
                             f"dormant={self._fmt_count(link.get('dormant_count', 0))}")
                if "instrument_balance" in link:
                    line += (f"  balance={self._fmt_amount(link['instrument_balance'])}  "
                             f"available={self._fmt_amount(link.get('available_balance', 0))}  "
                             f"held={self._fmt_amount(link.get('held_amount', 0))}")
                if "wallet_share" in link:
                    line += f"  share={float(link['wallet_share'] or 0.0) * 100:.1f}%"
                lines.append(line)
            if not pdata.get("product_links"):
                lines.append("  (no instrument links)")
        else:
            lines.append("No pops")
        self._update_static("pop-info", lines)

    # ------------------------------------------------------------------ Scope selectors (spec 60 §Scope selectors)

    def _set_select_options(self, select_id: str, options: list[tuple[str, str]],
                            scope_key: str, default: Optional[str]) -> None:
        """Write `options` to a Select if they changed, and pick the value: the
        chosen one when it still exists, otherwise the default (spec 60: a
        selector whose current value disappears moves to its default)."""
        try:
            select = self.query_one(f"#{select_id}", Select)
        except Exception:
            return
        if not options:
            options = [("(none)", SCOPE_NONE)]
            default = None
        values = {v for _, v in options}
        chosen = self._scope.get(scope_key)
        if chosen not in values:
            chosen = default if default in values else options[0][1]
        self._scope[scope_key] = chosen
        self._select_value_seen[select_id] = chosen
        if self._select_options.get(select_id) != options:
            self._select_options[select_id] = list(options)
            select.set_options(options)
        if select.value != chosen:
            select.value = chosen

    def _snapshot_product_ids(self, snap: dict) -> list[str]:
        ids: set[str] = set()
        for vdata in (snap.get("vendors", {}) or {}).values():
            ids.update((vdata.get("products", {}) or {}).keys())
        return sorted(ids)

    def _refresh_scope_selects(self, snap: dict) -> None:
        vendors = snap.get("vendors", {}) or {}
        pops = snap.get("pops", {}) or {}
        mal = snap.get("mal") or {}
        # World / Agents: one vendor, or MAL. Default: the first vendor id.
        vendor_ids = sorted(vendors.keys())
        agent_options = [(f"{vdata.get('vendor_label', vid)} ({vid})", vid)
                         for vid, vdata in sorted(vendors.items())]
        if mal and mal.get("mal_id"):
            agent_options.append(
                (f"{mal.get('mal_label', 'Market At Large')} ({mal['mal_id']})", mal["mal_id"]))
        self._set_select_options("world-agent-select", agent_options, "world-agent",
                                 vendor_ids[0] if vendor_ids else None)
        # World / Pops: one Pop. Default: the first Pop id.
        pop_ids = sorted(pops.keys())
        pop_options = [(f"{pops[pid].get('pop_label', pid)} ({pid})", pid) for pid in pop_ids]
        self._set_select_options("world-pop-select", pop_options, "world-pop",
                                 pop_ids[0] if pop_ids else None)
        # Books / Ledgers: All, or one product. Default: the first product id.
        product_ids = self._snapshot_product_ids(snap)
        books_options = [("All", SCOPE_ALL)] + [(pid, pid) for pid in product_ids]
        self._set_select_options("books-scope-select", books_options, "books-scope",
                                 product_ids[0] if product_ids else SCOPE_ALL)
        # Accounts / Balances: All, or one product, including the Pop and MAL
        # containers the snapshot carries as products of their own.
        container_products = {key[0] for key in self._container_balances}
        account_ids = sorted(set(product_ids) | container_products)
        acct_options = [("All", SCOPE_ALL)] + [(pid, pid) for pid in account_ids]
        self._set_select_options("accounts-scope-select", acct_options, "accounts-scope",
                                 account_ids[0] if account_ids else SCOPE_ALL)
        self._refresh_accounts_pop_select()

    def _accounts_pop_ids(self, product_id: str) -> list[str]:
        """Pop ids that have a row on this product (snapshot balances and
        movement rows alike)."""
        pops: set[str] = set()
        for key, bal in self._container_balances.items():
            if key[0] == product_id and bal["pop_id"]:
                pops.add(bal["pop_id"])
        return sorted(pops)

    def _refresh_accounts_pop_select(self) -> None:
        """Spec 60 §Scope selectors: a second selector, All Pops or one Pop,
        shown only when the selected product has containers scoped to a Pop.
        Default: the first Pop id that has a row on that product."""
        product = self._scope.get("accounts-scope")
        try:
            select = self.query_one("#accounts-pop-select", Select)
        except Exception:
            return
        pop_ids = self._accounts_pop_ids(product) if product and product != SCOPE_ALL else []
        if not pop_ids:
            select.display = False
            self._scope["accounts-pop"] = None
            return
        select.display = True
        options = [("All Pops", SCOPE_ALL)] + [(pid, pid) for pid in pop_ids]
        self._set_select_options("accounts-pop-select", options, "accounts-pop", pop_ids[0])

    # ------------------------------------------------------------------ Books / Accounts summaries (spec 60 §Views C/D)
    # The running totals shown here come from the snapshot (`ledgers[]`,
    # `containers[].movement_*`, spec 60 §Stage 3); events only write lines.

    def _render_books_tree(self) -> None:
        """Render a product-grouped hierarchy of ledger paths + net balances
        for the selected scope (spec 60 §Books and Accounts: a scope selector
        hides rows, it does not drop them)."""
        try:
            widget = self.query_one("#books-tree", Static)
        except Exception:
            return
        self._dirty.discard("books")
        if not self._books_by_path:
            widget.update("(no postings yet)")
            return
        scope = self._scope.get("books-scope") or SCOPE_ALL
        by_product: dict[str, list[dict]] = {}
        for entry in self._books_by_path.values():
            if scope != SCOPE_ALL and entry["product_id"] != scope:
                continue
            by_product.setdefault(entry["product_id"], []).append(entry)
        if not by_product:
            widget.update(Text(f"(no postings for {scope})"))
            return
        lines: list[str] = []
        for pid in sorted(by_product):
            lines.append(f"[bold]{_e(pid)}[/]")
            for entry in sorted(by_product[pid], key=lambda e: e["path"]):
                ccy = entry["currency"] or ""
                lines.append(
                    f"  {_e(entry['path'])}  "
                    f"[dim]ref={_e(entry['ledger_ref'])} n={entry['n']}[/]  "
                    f"net={entry['net']:,.{self._amount_scale_dp}f} {_e(ccy)}".rstrip()
                )
        widget.update(Text.from_markup("\n".join(lines)))

    def _render_accounts_tree(self) -> None:
        """Render Accounts hierarchy with authoritative current_balance + diagnostic
        movement_net (spec 60 §View D) for the selected scope.

        Authoritative `current_balance` comes from snapshot container payload
        (spec 52 §Container balance visibility contract); `movement_net` is
        an event-stream rollup and is presented separately as a diagnostic.
        """
        try:
            widget = self.query_one("#accounts-tree", Static)
        except Exception:
            return
        self._dirty.discard("accounts")
        if not self._accounts_by_path and not self._container_balances:
            widget.update("(no transfers yet)")
            return
        scope = self._scope.get("accounts-scope") or SCOPE_ALL
        pop_scope = self._scope.get("accounts-pop") or SCOPE_ALL
        # Index movement-derived nets by (product_id, path) so we can join
        # authoritative balance + movement on the same line. A context-scoped
        # container has one path per holder and, at a custodian, per claim
        # (spec 52 §Money storage), so rows never collapse.
        by_pc: dict[tuple[str, str], dict] = {}
        for entry in self._accounts_by_path.values():
            by_pc[(entry["product_id"], entry.get("path") or "")] = entry
        # Group containers per product for the tree.
        per_product: dict[str, list[dict]] = {}
        for (pid, cref, holder_id, claim_ref), bal in self._container_balances.items():
            per_product.setdefault(pid, []).append({
                "product_id": pid,
                "container_ref": cref,
                "pop_id": bal["pop_id"],
                "holder_id": holder_id,
                "claim_ref": claim_ref,
                "path": bal.get("path"),
                "currency": bal.get("currency"),
                "current_balance": bal.get("current_balance"),
                "opening_balance": bal.get("opening_balance"),
                "scheduled_total": bal.get("scheduled_total"),
                "is_sink": bal.get("is_sink"),
                "movement": by_pc.get((pid, bal.get("path") or "")),
            })
        # Also surface movement-only entries (no authoritative balance row yet).
        for (pid, path), entry in by_pc.items():
            cref = entry.get("container_ref") or ""
            if not any((c.get("path") or "") == path for c in per_product.get(pid, [])):
                per_product.setdefault(pid, []).append({
                    "product_id": pid,
                    "container_ref": cref,
                    "pop_id": None,
                    "path": entry.get("path"),
                    "currency": entry.get("currency"),
                    "current_balance": None,
                    "opening_balance": None,
                    "scheduled_total": None,
                    "is_sink": None,
                    "movement": entry,
                })
        if scope != SCOPE_ALL:
            per_product = {pid: rows for pid, rows in per_product.items() if pid == scope}
            if pop_scope != SCOPE_ALL:
                # One Pop: its rows of the product, beside the product's own
                # (unscoped) containers.
                per_product = {
                    pid: [c for c in rows if not c.get("pop_id") or c.get("pop_id") == pop_scope]
                    for pid, rows in per_product.items()
                }
        if not per_product or not any(per_product.values()):
            widget.update(Text(f"(no containers for {scope}"
                               + (f" / {pop_scope}" if pop_scope != SCOPE_ALL else "") + ")"))
            return
        lines: list[str] = []
        for pid in sorted(per_product):
            lines.append(f"[bold]{_e(pid)}[/]")
            for c in sorted(per_product[pid], key=lambda e: (e.get("path") or "")):
                ccy = c["currency"] or ""
                bal = c["current_balance"]
                bal_str = (f"current={bal:,.{self._amount_scale_dp}f} {_e(ccy)}".rstrip()
                            if bal is not None else "current=[dim]?[/]")
                movement = c.get("movement")
                if movement is not None:
                    mn = movement["net"]
                    move_str = (f"[dim]movement_net={mn:,.{self._amount_scale_dp}f} "
                                 f"n={movement['n']}[/]")
                else:
                    move_str = "[dim]movement_net=0 n=0[/]"
                # Spec 60 §View D (ADR-0008): a deposit row names its holder
                # and the holder's claim; a Pop row names the Pop.
                if c.get("pop_id"):
                    pop_tag = f" pop={_e(c['pop_id'])}"
                elif c.get("holder_id"):
                    pop_tag = f" holder={_e(c['holder_id'])}"
                else:
                    pop_tag = ""
                if c.get("claim_ref"):
                    pop_tag += f" claim={_e(c['claim_ref'])}"
                lines.append(
                    f"  {_e(c.get('path') or c['container_ref'])}  "
                    f"[dim]ref={_e(c['container_ref'])}{pop_tag}[/]  "
                    f"[bold]{bal_str}[/]  {move_str}".rstrip()
                )
        widget.update(Text.from_markup("\n".join(lines)))

    def _refresh_agent_targets(self, snap: dict) -> None:
        """Populate the agent-controls target selector from snapshot vendors/products.

        Spec 51 §Agent controls: commands require explicit agent/product target
        context. The select widget enumerates every (vendor_id, product_id) pair
        and is the required input for gate-change commands.
        """
        targets: list[tuple[str, str, str]] = []
        for vid, vdata in snap.get("vendors", {}).items():
            vlabel = vdata.get("vendor_label", vid)
            for pid, pdata in vdata.get("products", {}).items():
                plabel = pdata.get("product_label", pid)
                targets.append((vid, pid, f"{vlabel} / {plabel}"))
        if targets == self._agent_targets:
            return
        self._agent_targets = targets
        try:
            select = self.query_one("#agent-target-select", Select)
        except Exception:
            return
        options = [(label, f"{vid}::{pid}") for vid, pid, label in targets]
        if not options:
            options = [("(no target)", SCOPE_NONE)]
        select.set_options(options)
        # Preserve previous selection if still valid; otherwise pick the first.
        keys = {v for _, v in options}
        if self._selected_target_key not in keys:
            self._selected_target_key = options[0][1]
        select.value = self._selected_target_key

    def _refresh_counterparties(self, snap: dict) -> None:
        """Spec 60 §World / Controls: the counterparty options are every
        vendor and every Pop of the snapshot. `MAL` is not an option."""
        options: list[tuple[str, str]] = []
        for vid, vdata in sorted((snap.get("vendors") or {}).items()):
            options.append((vid, f"vendor · {vdata.get('vendor_label', vid)}"))
        for pid, pdata in sorted((snap.get("pops") or {}).items()):
            options.append((pid, f"pop · {pdata.get('pop_label', pid)}"))
        if options != self._counterparties:
            self._counterparties = options
            try:
                select = self.query_one("#counterparty-select", Select)
            except Exception:
                return
            select.set_options([("(no counterparty)", SCOPE_NONE)]
                               + [(label, cid) for cid, label in options])
            if self._selected_counterparty not in {cid for cid, _ in options}:
                self._selected_counterparty = SCOPE_NONE
            select.value = self._selected_counterparty
        self._update_counterparty_buttons()

    def _resolve_counterparty(self) -> str | None:
        val = self._selected_counterparty
        if not val or val == SCOPE_NONE or val not in {cid for cid, _ in self._counterparties}:
            return None
        return val

    def _update_counterparty_buttons(self) -> None:
        """DisableTx / EnableTx stay disabled until both the creditor product
        and the counterparty are selected."""
        vid, pid = self._resolve_target()
        ready = vid is not None and pid is not None and self._resolve_counterparty() is not None
        for bid in ("btn-enable-tx", "btn-disable-tx"):
            try:
                self.query_one(f"#{bid}", Button).disabled = not ready
            except Exception:
                pass

    def _resolve_target(self) -> tuple[str | None, str | None]:
        """Return (vendor_id, product_id) for the currently-selected target, or (None, None)."""
        try:
            select = self.query_one("#agent-target-select", Select)
        except Exception:
            return None, None
        val = select.value
        if not val or val == SCOPE_NONE:
            return None, None
        self._selected_target_key = val
        try:
            vid, pid = val.split("::", 1)
            return vid, pid
        except ValueError:
            return None, None

    # ------------------------------------------------------------------ detail panes (spec 60 §Selected-row detail)

    def _set_detail(self, detail_id: str, content: Text | str) -> None:
        try:
            self.query_one(f"#{detail_id}", Static).update(content)
        except Exception:
            pass

    def _log_entry_detail(self, entry: dict) -> Text:
        if entry.get("event") is None:
            text = Text()
            text.append("client notice", style="bold")
            text.append(f"\n  {entry.get('text', '')}")
            text.append(f"\n  {NO_EVENT_PAYLOAD}", style="dim")
            return text
        return _detail_text(str(entry.get("event", "")), entry.get("data") or {})

    def on_selectable_rich_log_line_selected(
        self, event: SelectableRichLog.LineSelected) -> None:
        """Spec 60 §Selected-row detail: render the selected row's full payload
        in the matching detail pane (Pipeline, Books, Accounts and Logs)."""
        log_id = event.log_id
        detail_id = self.LOG_DETAIL_IDS.get(log_id or "")
        if detail_id is None:
            return
        line_idx = event.line_index
        payloads = self._log_payloads.get(log_id, [])
        if line_idx is None:
            self._set_detail(detail_id, NO_ROW_SELECTED)
            return
        if not (0 <= line_idx < len(payloads)):
            # Defensive: this means an event wrote a row to the log without
            # adding a matching payload entry (or vice versa). Surface the
            # drift loudly instead of silently falling back to "(no row
            # selected)".
            self._set_detail(
                detail_id,
                Text(f"(row index {line_idx} out of range; payload list has "
                     f"{len(payloads)} entries — internal drift, please report)",
                     style="red"),
            )
            return
        self._set_detail(detail_id, self._log_entry_detail(payloads[line_idx]))

    def _refresh_obligation_detail(self) -> None:
        """Spec 60 §Selected-row detail, Obligations: every field of the
        selected invoice and its latest settlement when one exists."""
        sel = self._obligations_selected_entity
        inv = self._invoices.get(sel[1]) if sel is not None else None
        if sel is None or inv is None:
            self._set_detail("obligations-detail", NO_ROW_SELECTED)
            return
        entity_type, entity_id = sel
        payable = inv.get("payable", True)
        title = (f"{entity_type}: {entity_id}" + ("  (non-payable)" if not payable else "")
                 + ("  (on hold)" if self._on_hold.get(entity_id) else ""))
        resolution = self._resolutions.get(entity_id)
        self._set_detail(
            "obligations-detail",
            _detail_text(title, inv, ("latest settlement", resolution)),
        )

    def _refresh_message_detail(self) -> None:
        """Spec 60 §Selected-row detail, Messages: every field of the message,
        including body, read state and correlation ids."""
        msg = self._selected_message()
        if msg is None:
            self._set_detail("messages-detail", NO_ROW_SELECTED)
            return
        shown = {k: v for k, v in msg.items() if not k.startswith("_")}
        shown.setdefault("read", False)
        shown.setdefault("invoice_id", None)
        shown.setdefault("settlement_demand_id", None)
        self._set_detail("messages-detail",
                         _detail_text(f"message: {msg.get('message_id')}", shown))

    # ------------------------------------------------------------------ selection / selectors

    def on_select_changed(self, event: Select.Changed) -> None:
        sid = event.select.id
        if sid == "agent-target-select":
            self._selected_target_key = event.value  # type: ignore[assignment]
            self._update_counterparty_buttons()
        elif sid == "counterparty-select":
            self._selected_counterparty = event.value  # type: ignore[assignment]
            self._update_counterparty_buttons()
        elif sid in ("obligations-agent-select",
                      "obligations-role-select",
                      "obligations-queue-select"):
            # Spec 60 §Once per tick: a filter change refreshes at once.
            self._refresh_obligations()
        elif sid in ("messages-severity-select",
                      "messages-agent-select",
                      "messages-read-select"):
            self._refresh_messages()
        elif sid in ("world-agent-select", "world-pop-select", "books-scope-select",
                      "accounts-scope-select", "accounts-pop-select"):
            if sid not in self._select_options:
                # The compose-time placeholder: no snapshot has filled this
                # selector yet, so there is no choice to record.
                return
            if event.value != event.select.value:
                # A stale Changed from an option rewrite; the current value
                # has already been rendered.
                return
            value = event.value if isinstance(event.value, str) else None
            if value == SCOPE_NONE:
                value = None
            if self._select_value_seen.get(sid) == value:
                # The echo of a value this client wrote itself.
                return
            self._select_value_seen[sid] = value
            key = {
                "world-agent-select": "world-agent",
                "world-pop-select": "world-pop",
                "books-scope-select": "books-scope",
                "accounts-scope-select": "accounts-scope",
                "accounts-pop-select": "accounts-pop",
            }[sid]
            if self._scope.get(key) == value and sid != "accounts-scope-select":
                return
            self._scope[key] = value
            # Spec 60 §Scope selectors: changing a selector refreshes that
            # sub-tab at once.
            if key == "world-agent":
                self._render_world_agents()
            elif key == "world-pop":
                self._render_world_pops()
            elif key == "books-scope":
                self._render_books_tree()
            elif key == "accounts-scope":
                self._refresh_accounts_pop_select()
                self._render_accounts_tree()
            elif key == "accounts-pop":
                self._render_accounts_tree()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """Spec 60 §View E/F: clicking a row in Obligations / Messages selects
        that entity. Selection-scoped action buttons recompute disabled state.

        Local selection ALWAYS keys by `invoice_id` so the actionability
        lookup against `self._invoices` (which is keyed by invoice_id) works
        for both fee and settlement_demand category invoices. The engine API
        still supports demand-id targeting; the TUI uses invoice-id internally
        to keep local widget state coherent (regression: previously a demand
        row selected by `settlement_demand_id` could never become actionable
        because `self._invoices.get(<demand_id>)` returns None).
        """
        lv_id = event.list_view.id
        idx = event.list_view.index
        if idx is None:
            return
        if lv_id == "obligations-list":
            matching = self._filtered_obligation_invoices()
            if 0 <= idx < len(matching):
                inv = matching[idx]
                # entity_type reflects category for ack semantics; entity_id is
                # always the invoice_id for local-lookup correctness.
                entity_type = ("settlement_demand"
                               if inv.get("invoice_category") == "settlement_demand"
                               else "invoice")
                entity_id = inv["invoice_id"]
                self._obligations_selected_entity = (entity_type, entity_id)
                self._refresh_obligation_detail()
                self._update_obligations_action_buttons()
        elif lv_id == "messages-list":
            filtered = self._filtered_messages()
            if 0 <= idx < len(filtered):
                self._messages_selected_id = filtered[idx].get("message_id")
                self._refresh_message_detail()
                self._update_messages_action_buttons()

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        """A section (or sub-tab) is complete and current when it is shown
        (spec 60 §Display rules): flush the blocks it hosts. The sub-tab
        bindings are listed in the footer only while a section with sub-tabs
        is active."""
        tc_id = event.tabbed_content.id
        pane_id = event.pane.id if event.pane is not None else None
        if tc_id == "tabs":
            self.refresh_bindings()
            section_blocks = {
                "tab-books": {"books"},
                "tab-accounts": {"accounts"},
                "tab-obligations": {"obligations"},
                "tab-messages": {"messages"},
            }.get(pane_id or "", set())
            self._flush_dirty(section_blocks)
        elif tc_id == "books-subtabs" and pane_id == "books-ledgers":
            self._flush_dirty({"books"})
        elif tc_id == "accounts-subtabs" and pane_id == "accounts-balances":
            self._flush_dirty({"accounts"})

    def _flush_dirty(self, blocks: set[str]) -> None:
        for block in blocks & self._dirty:
            if block == "books":
                self._render_books_tree()
            elif block == "accounts":
                self._render_accounts_tree()
            elif block == "obligations":
                self._refresh_obligations()
            elif block == "messages":
                self._refresh_messages()
            self._dirty.discard(block)

    # ------------------------------------------------------------------ sub-tabs (spec 60 §Sub-tabs)

    def _active_section(self) -> str:
        try:
            return self.query_one("#tabs", TabbedContent).active
        except Exception:
            return ""

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("subtab_prev", "subtab_next"):
            # Hidden from the footer unless the active section has sub-tabs.
            return True if self._active_section() in self.SECTION_SUBTABS else None
        return True

    def _step_subtab(self, delta: int) -> None:
        section = self._active_section()
        spec = self.SECTION_SUBTABS.get(section)
        if spec is None:
            return
        tc_id, panes = spec
        try:
            tc = self.query_one(f"#{tc_id}", TabbedContent)
        except Exception:
            return
        try:
            idx = panes.index(tc.active)
        except ValueError:
            idx = 0
        tc.active = panes[(idx + delta) % len(panes)]

    def action_subtab_prev(self) -> None:
        self._step_subtab(-1)

    def action_subtab_next(self) -> None:
        self._step_subtab(+1)

    def _reset_subtabs_and_scopes(self) -> None:
        """Spec 60 §Sub-tabs: a world reset returns every section to its first
        sub-tab and clears every scope selector."""
        for tc_id, panes in self.SECTION_SUBTABS.values():
            try:
                self.query_one(f"#{tc_id}", TabbedContent).active = panes[0]
            except Exception:
                pass
        self._scope.clear()
        self._select_options.clear()
        self._mal_id = None
        self._set_select_options("world-agent-select", [], "world-agent", None)
        self._set_select_options("world-pop-select", [], "world-pop", None)
        self._set_select_options("books-scope-select", [("All", SCOPE_ALL)], "books-scope", SCOPE_ALL)
        self._set_select_options("accounts-scope-select", [("All", SCOPE_ALL)],
                                 "accounts-scope", SCOPE_ALL)
        self._refresh_accounts_pop_select()
        # The placeholders above are not choices: the next snapshot applies
        # every default.
        self._scope.clear()

    # ------------------------------------------------------------------ world reset

    def _reset_world_state(self, reason: str) -> None:
        """Wipe all accumulating client-side state when a fresh world is detected.

        Triggers (any of):
        - `world_restarted` SSE event arrives with a new world_generation.
        - A state_snapshot arrives with a world_generation different from the
          one we last observed (e.g., reload bumped it).
        - A state_snapshot arrives with tick_id < last_tick_id (e.g., server
          restarted as a new process via dev.py wrapper — generation goes 0
          and tick goes 0 even though the TUI saw N>0 previously).
        - A reconnect after `server_shutdown`.

        Spec 60 §Text lifecycle banner: world_restarting/world_restarted are
        expected lifecycle transitions, not errors — the banner already
        reflects them. This helper additionally guarantees the displayed
        counters/logs/queues do NOT carry stale data forward, and returns
        every section to its first sub-tab (spec 60 §Sub-tabs).
        """
        # Movement / hierarchy / payload mirrors.
        self._books_by_path.clear()
        self._accounts_by_path.clear()
        self._container_balances.clear()
        for log_id in self._log_payloads:
            self._log_payloads[log_id].clear()
        # Obligations + messages.
        self._invoices.clear()
        self._resolutions.clear()
        self._invoice_closed_tick.clear()
        self._invoice_seq.clear()
        self._on_hold.clear()
        self._messages.clear()
        # History join and Older state belong to the world generation.
        self._max_applied_seq = 0
        self._last_snapshot_seq = 0
        self._retained_from_tick = None
        self._last_committed_tick = None
        for log_id in self.LOG_IDS:
            self._fetched_lines[log_id] = 0
            self._fetched_oldest_tick[log_id] = None
        self._obligations_selected_entity = None
        self._messages_selected_id = None
        self._obligation_row_keys = None
        self._message_row_keys = None
        self._obligation_row_texts.clear()
        self._message_row_texts.clear()
        self._dirty.clear()
        self._last_snapshot = None
        self._last_tick_summary = None
        self._current_tick = 0
        # Summary blocks.
        for static_id in ("books-tree", "accounts-tree", "vendor-info", "pop-info",
                          "world-summary-info"):
            try:
                self.query_one(f"#{static_id}", Static).update("(reset on world restart)")
            except Exception:
                pass
        # Detail panes.
        for detail_id in ("pipeline-detail", "books-detail", "accounts-detail",
                          "event-detail", "obligations-detail", "messages-detail"):
            self._set_detail(detail_id, NO_ROW_SELECTED)
        # Clear all log widgets so old lines don't carry over; the cursor goes
        # with the lines.
        for log_id in self.LOG_IDS:
            try:
                log = self.query_one(f"#{log_id}", SelectableRichLog)
                log.clear()
                log.cursor_line = None
                log.selection_anchor = None
            except Exception:
                pass
        self._reset_subtabs_and_scopes()
        # Refresh visible obligations + messages views.
        self._refresh_obligations()
        self._refresh_messages()
        self._render_books_tree()
        self._render_accounts_tree()
        self._refresh_history_controls()
        self._log_line(f"[magenta]world_state_reset[/] reason={_e(reason)}")

    def select_obligation_entity(self, entity_type: str, entity_id: str) -> None:
        """Programmatic selection helper (exposed for tests + drill-through).

        `entity_id` MUST be an invoice_id (the TUI's internal lookup key)
        regardless of category — see `on_list_view_selected` for the
        rationale. Callers that have a settlement_demand_id should resolve
        it to the matching invoice via `_invoices` before calling here.
        """
        self._obligations_selected_entity = (entity_type, entity_id)
        self._refresh_obligations()
        self._refresh_obligation_detail()
        self._update_obligations_action_buttons()

    def select_message(self, message_id: str) -> None:
        """Programmatic selection helper (exposed for tests + drill-through)."""
        self._messages_selected_id = message_id
        self._refresh_messages()

    # ------------------------------------------------------------------ obligations / messages (spec 60 §Views E/F)

    def _filtered_obligation_invoices(self) -> list[dict]:
        try:
            agent_sel = self.query_one("#obligations-agent-select", Select)
            role_sel = self.query_one("#obligations-role-select", Select)
            queue_sel = self.query_one("#obligations-queue-select", Select)
        except Exception:
            return []
        agent_id = agent_sel.value
        role_side = role_sel.value or "creditor"
        queue = queue_sel.value or "issued"
        matching: list[dict] = []
        if not agent_id or agent_id == SCOPE_NONE:
            return matching
        for inv in sorted(self._invoices.values(),
                          key=lambda d: (str(d.get("invoice_issue_date", "")),
                                          str(d.get("invoice_id", "")))):
            creditor = inv.get("creditor_agent_id")
            debtor = inv.get("debtor_agent_id")
            if role_side == "creditor":
                if queue == "issued":
                    if creditor != agent_id:
                        continue
                else:
                    if creditor != agent_id or debtor == agent_id:
                        continue
            else:  # debtor
                if queue == "issued":
                    if debtor != agent_id or creditor == agent_id:
                        continue
                else:
                    if debtor != agent_id:
                        continue
            matching.append(inv)
        return matching

    def _format_obligation_row(self, inv: dict) -> str:
        """Build the Rich-markup row for an obligation. Status color tag and
        non-payable marker are part of the row text per spec 73 §R6. Exposed
        for tests + diagnostics so the markup contract is independently verifiable."""
        resolution = self._resolutions.get(inv["invoice_id"])
        status = (resolution.get("final_status", "?") if resolution
                  else inv.get("settlement_status", "pending"))
        color = {
            "paid": "green",
            "failed": "red",
            "pending": "yellow",
            "netted_internal": "dim",
        }.get(status, "white")
        payable_mark = " [dim](non-payable)[/]" if not inv.get("payable", True) else ""
        # Spec 60 §Stage 3 / spec 52 §Snapshot additions: `on_hold` from the
        # snapshot, so a held obligation shows as held after a reconnect.
        held_mark = " [yellow](held)[/]" if self._on_hold.get(inv["invoice_id"]) else ""
        return (
            f"[{color}]●[/] {_e(inv['invoice_id'])} · {_e(inv.get('invoice_category'))} · "
            f"{self._fmt_amount(inv.get('amount'))} · "
            f"issue={_e(inv.get('invoice_issue_date'))} "
            f"due={_e(inv.get('payment_due_date'))} "
            f"[{color}]{_e(status)}[/]{held_mark}{payable_mark}"
        )

    def _rebuild_list(self, lv: ListView, rows: list[str], keys: list[str],
                      selected_key: Optional[str], placeholder: str) -> Optional[list[str]]:
        """Fill a ListView with rows, doing the least work that makes it
        current (spec 60 §Bounded work, §Stable lists):

        - same row keys: only labels whose text changed are updated, so the
          selected row and the scroll position stay;
        - rows appended at the end (the usual case for a growing list of
          unread messages or open obligations): the new rows are appended;
        - anything else: the list is rebuilt and the selection re-applied
          by key, with the scroll position restored.

        Returns the keys now shown (None for the placeholder).
        """
        is_obligations = lv.id == "obligations-list"
        current_keys = (self._obligation_row_keys if is_obligations else self._message_row_keys)
        current_texts = (self._obligation_row_texts if is_obligations
                         else self._message_row_texts)
        if not rows:
            if current_keys is not None or len(lv.children) == 0:
                lv.clear()
                lv.append(ListItem(Label(placeholder)))
            current_texts.clear()
            return None
        items = list(lv.children)
        if current_keys is not None and len(items) == len(current_keys):
            common = len(current_keys)
            if keys[:common] == current_keys:
                # Update changed labels in place.
                for item, key, text in zip(items, current_keys, rows):
                    if current_texts.get(key) != text:
                        try:
                            item.query_one(Label).update(text)
                        except Exception:
                            break
                        current_texts[key] = text
                else:
                    # Append the new rows, if any.
                    for text, key in zip(rows[common:], keys[common:]):
                        lv.append(ListItem(Label(text)))
                        current_texts[key] = text
                    for key in set(current_texts) - set(keys):
                        current_texts.pop(key, None)
                    return keys
        scroll_y = lv.scroll_offset.y
        lv.clear()
        current_texts.clear()
        new_index: Optional[int] = None
        for i, (text, key) in enumerate(zip(rows, keys)):
            lv.append(ListItem(Label(text)))
            current_texts[key] = text
            if selected_key is not None and key == selected_key:
                new_index = i
        if new_index is not None:
            try:
                lv.index = new_index
            except Exception:
                pass
        if scroll_y:
            def _restore(y: int = scroll_y) -> None:
                try:
                    lv.scroll_to(y=y, animate=False)
                except Exception:
                    pass
            self.call_after_refresh(_restore)
        return keys

    def _refresh_obligations(self) -> None:
        """Spec 60 §View E + spec 73 §R6: populate scrollable ListView with
        status-coloured rows and selected-row highlight via ListItem ids."""
        try:
            lv = self.query_one("#obligations-list", ListView)
        except Exception:
            return
        self._dirty.discard("obligations")
        matching = self._filtered_obligation_invoices()
        sel_invoice_id = (self._obligations_selected_entity[1]
                          if self._obligations_selected_entity is not None else None)
        rows = [self._format_obligation_row(inv) for inv in matching]
        keys = [inv["invoice_id"] for inv in matching]
        self._obligation_row_keys = self._rebuild_list(
            lv, rows, keys, sel_invoice_id, "(no obligations matching current filters)")
        # Spec 60 §Selected-row detail: when the selected row leaves the
        # list, the selection clears and the pane returns to no selection.
        if sel_invoice_id is not None and sel_invoice_id not in self._invoices:
            self._obligations_selected_entity = None
        self._refresh_obligation_detail()
        self._update_obligations_action_buttons()

    def _update_obligations_action_buttons(self) -> None:
        """Spec 73 §R6: action buttons disabled when no actionable selection."""
        sel = self._obligations_selected_entity
        invoice = None
        if sel is not None:
            _et, eid = sel
            invoice = self._invoices.get(eid)
        actionable = invoice is not None and invoice.get("payable", True) and not (
            self._resolutions.get(invoice.get("invoice_id"))
            and self._resolutions[invoice["invoice_id"]].get("final_status") == "paid"
        )
        for bid in ("btn-pay-now", "btn-hold", "btn-release-hold"):
            try:
                btn = self.query_one(f"#{bid}", Button)
                btn.disabled = not actionable
            except Exception:
                pass

    def _filtered_messages(self) -> list[dict]:
        try:
            sev_sel = self.query_one("#messages-severity-select", Select)
            agent_sel = self.query_one("#messages-agent-select", Select)
            read_sel = self.query_one("#messages-read-select", Select)
        except Exception:
            return []
        severity_filter = sev_sel.value
        agent_filter = agent_sel.value
        read_filter = read_sel.value
        out: list[dict] = []
        for msg in self._messages:
            if severity_filter and severity_filter != SCOPE_ALL:
                if msg.get("severity") != severity_filter:
                    continue
            if agent_filter and agent_filter != SCOPE_ALL:
                if msg.get("agent_id") != agent_filter:
                    continue
            if read_filter == "unread" and msg.get("read"):
                continue
            out.append(msg)
        return out

    def _format_message_row(self, msg: dict) -> str:
        severity = msg.get("severity", "info")
        color = {"info": "cyan", "warning": "yellow", "critical": "red"}.get(severity, "cyan")
        correlated = msg.get("invoice_id") or msg.get("settlement_demand_id") or "-"
        read_mark = " [dim](read)[/]" if msg.get("read") else ""
        return (
            f"[{color}]●[/] {_e(severity)} · {_e(msg.get('message_type'))} "
            f"· agent={_e(msg.get('agent_id'))} · entity={_e(correlated)} "
            f"· {_e(msg.get('body', ''))}{read_mark}"
        )

    def _refresh_messages(self) -> None:
        """Spec 60 §View F + spec 73 §R7: populate ListView; recompute action
        button disabled state (selection-scoped + correlation-aware)."""
        try:
            lv = self.query_one("#messages-list", ListView)
        except Exception:
            return
        self._dirty.discard("messages")
        filtered = self._filtered_messages()
        sel_id = self._messages_selected_id
        rows = [self._format_message_row(m) for m in filtered]
        keys = [str(m.get("message_id")) for m in filtered]
        self._message_row_keys = self._rebuild_list(
            lv, rows, keys, sel_id, "(no messages matching current filters)")
        if sel_id is not None and self._selected_message() is None:
            self._messages_selected_id = None
        self._refresh_message_detail()
        self._update_messages_action_buttons()

    def _selected_message(self) -> Optional[dict]:
        sid = self._messages_selected_id
        if sid is None:
            return None
        for m in self._messages:
            if m.get("message_id") == sid:
                return m
        return None

    def _update_messages_action_buttons(self) -> None:
        """Spec 73 §R7: mark-read disabled with no selection; drill-through
        additionally disabled when selected message has no correlation."""
        msg = self._selected_message()
        try:
            mark_read_btn = self.query_one("#btn-messages-mark-read", Button)
            drill_btn = self.query_one("#btn-messages-drill", Button)
        except Exception:
            return
        if msg is None:
            mark_read_btn.disabled = True
            drill_btn.disabled = True
            return
        mark_read_btn.disabled = False
        # Drill-through requires correlation entity.
        has_corr = bool(msg.get("invoice_id") or msg.get("settlement_demand_id"))
        drill_btn.disabled = not has_corr

    def _refresh_agent_selectors(self, snap: dict) -> None:
        """Populate obligation + message agent filters from snapshot vendors."""
        agents = sorted(snap.get("vendors", {}).keys())
        if agents == self._known_agent_ids:
            return
        self._known_agent_ids = agents
        try:
            ob_sel = self.query_one("#obligations-agent-select", Select)
            ob_options = [(a, a) for a in agents] or [("(no agent)", SCOPE_NONE)]
            ob_sel.set_options(ob_options)
            if ob_sel.value in {SCOPE_NONE, None} and agents:
                ob_sel.value = agents[0]
        except Exception:
            pass
        try:
            msg_sel = self.query_one("#messages-agent-select", Select)
            msg_options = [("All agents", SCOPE_ALL)] + [(a, a) for a in agents]
            msg_sel.set_options(msg_options)
            if msg_sel.value is None:
                msg_sel.value = SCOPE_ALL
        except Exception:
            pass

    # ------------------------------------------------------------------ speed display

    def _refresh_speed_button(self) -> None:
        """Update the Run-strip speed button label + active highlight.

        Label format: "Speed: 2×" — integer-typed when the multiplier is a
        whole number, otherwise a compact decimal so arbitrary-scalar values
        set via API (per spec 51) are readable.
        """
        try:
            btn = self.query_one("#btn-speed", Button)
        except Exception:
            return
        m = self._speed_multiplier
        if abs(m - round(m)) < 1e-6:
            label = f"Speed: {int(round(m))}×"
        else:
            label = f"Speed: {m:g}×"
        btn.label = label
        # Variant acts as visual highlight: baseline 1× keeps the neutral look,
        # anything faster uses `warning` so operators notice they're off-default.
        btn.variant = "default" if abs(m - 1.0) < 1e-6 else "warning"

    # ------------------------------------------------------------------ button handlers

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id
        if bid == "btn-exit":
            # Client-local session action: no HTTP call of any kind
            # (spec 51 §Client session exit).
            self.action_exit_client()
            return
        if bid == "btn-reconnect":
            # Client-local: only re-opens /events + re-reads /snapshot
            # (spec 51 §Client session reconnect).
            self.action_reconnect_client()
            return
        if bid and bid.startswith("older-") and bid[6:] in self.LOG_IDS:
            # Spec 60 §Stage 3: Older steps the section back by N ticks.
            self._request_older(bid[6:])
            return
        if bid and bid.startswith("live-") and bid[5:] in self.LOG_IDS:
            self._return_live(bid[5:])
            return
        try:
            if bid == "btn-resume":
                r = await self._http.post("/control/resume")
                self._log_control_response("resume", r)
            elif bid == "btn-pause":
                r = await self._http.post("/control/pause")
                self._log_control_response("pause", r)
            elif bid == "btn-next-day":
                r = await self._http.post("/control/next_day")
                self._log_control_response("next_day", r)
            elif bid == "btn-reload":
                r = await self._http.post("/control/reload_config")
                self._log_control_response("reload_config", r)
            elif bid == "btn-shutdown":
                r = await self._http.post("/control/shutdown")
                self._log_control_response("shutdown", r)
            elif bid == "btn-speed":
                # Spec 51/52: cycle 1× → 2× → 3× → 1×. Compute next value from
                # the server-authoritative _speed_multiplier (updated via
                # speed_changed + state_snapshot), then POST.
                cycle = self._speed_cycle
                current = self._speed_multiplier
                try:
                    idx = cycle.index(current)
                    nxt = cycle[(idx + 1) % len(cycle)]
                except ValueError:
                    # Current speed isn't on the cycle (e.g., API-set arbitrary
                    # scalar). Snap to 1× to give the operator a known-good step.
                    nxt = cycle[0]
                r = await self._http.post("/control/speed", json={"multiplier": nxt})
                self._log_control_response("speed", r)
            elif bid in ("btn-pay-now", "btn-hold", "btn-release-hold"):
                # Spec 33 §Operator action binding: actions target invoice_id /
                # settlement_demand_id. TUI keeps local selection keyed by
                # invoice_id (see on_list_view_selected) and POSTs with the
                # invoice path consistently. The engine API still accepts
                # demand-id targeting (covered by engine tests) — the TUI just
                # uses one consistent key for its own state.
                sel = self._obligations_selected_entity
                if sel is None:
                    self._log_line(
                        "[red]action rejected locally: no entity selected (spec 33)[/]"
                    )
                    return
                _entity_type, invoice_id = sel
                action_route = {
                    "btn-pay-now": "pay_now",
                    "btn-hold": "hold",
                    "btn-release-hold": "release_hold",
                }[bid]
                # Enforce non-payable rule client-side too (spec 60 §View E).
                inv = self._invoices.get(invoice_id)
                if inv is not None and not inv.get("payable", True):
                    self._log_line(
                        "[red]action rejected locally: entity is non-payable[/]"
                    )
                    return
                await self._http.post(f"/actions/{action_route}", json={
                    "entity_type": "invoice",
                    "entity_id": invoice_id,
                })
            elif bid == "btn-messages-mark-read":
                if self._messages_selected_id is None:
                    return
                for msg in self._messages:
                    if msg.get("message_id") == self._messages_selected_id:
                        msg["read"] = True
                # Spec 60 §Once per tick: an operator action refreshes at once.
                self._refresh_messages()
            elif bid == "btn-messages-drill":
                # Drill-through: select the correlated entity in Obligations
                # (spec 60 §View F). Local selection is invoice-keyed (see
                # on_list_view_selected) so we resolve a settlement_demand_id
                # correlation back to its invoice_id before selecting.
                sel_msg = None
                for msg in self._messages:
                    if msg.get("message_id") == self._messages_selected_id:
                        sel_msg = msg
                        break
                if sel_msg is None:
                    return
                target_invoice_id: Optional[str] = sel_msg.get("invoice_id")
                entity_type = "invoice"
                if target_invoice_id is None and sel_msg.get("settlement_demand_id"):
                    demand_id = sel_msg["settlement_demand_id"]
                    # Find the invoice that aggregates this demand id.
                    for inv_id, inv in self._invoices.items():
                        if (inv.get("settlement_demand_id") == demand_id
                                or demand_id == inv.get("invoice_id")):
                            target_invoice_id = inv_id
                            entity_type = "settlement_demand"
                            break
                if target_invoice_id is None:
                    self._log_line(
                        "[yellow]message has no correlated obligation entity[/]"
                    )
                    return
                self._switch_tab("tab-obligations")
                # select_obligation_entity does refresh + button update.
                self.select_obligation_entity(entity_type, target_invoice_id)
                # Land in the Obligations list. This also outranks the focus
                # notice the clicked button's pane has just queued, which
                # would otherwise re-activate Messages.
                try:
                    self.query_one("#obligations-list", ListView).focus()
                except Exception:
                    pass
            elif bid in ("btn-open-ob", "btn-close-ob", "btn-open-tx", "btn-close-tx"):
                ctype = {
                    "btn-open-ob": "OpenOnboarding",
                    "btn-close-ob": "CloseOnboarding",
                    "btn-open-tx": "OpenTransacting",
                    "btn-close-tx": "CloseTransacting",
                }[bid]
                vid, pid = self._resolve_target()
                if vid is None or pid is None:
                    self._log_line(
                        f"[red]{ctype}[/] rejected locally: "
                        "no agent target selected (spec 51 §Agent controls)"
                    )
                    return
                await self._http.post("/command", json={
                    "command_id": str(uuid.uuid4()),
                    "command_type": ctype,
                    "vendor_id": vid,
                    "product_id": pid,
                })
            elif bid in ("btn-disable-tx", "btn-enable-tx"):
                # Spec 60 §World / Controls (ADR-0007): one creditor product
                # and one counterparty, both explicit.
                ctype = "DisableTx" if bid == "btn-disable-tx" else "EnableTx"
                vid, pid = self._resolve_target()
                counterparty = self._resolve_counterparty()
                if vid is None or pid is None or counterparty is None:
                    self._log_line(
                        f"[red]{ctype}[/] rejected locally: "
                        "select a creditor product and a counterparty"
                    )
                    return
                await self._http.post("/command", json={
                    "command_id": str(uuid.uuid4()),
                    "command_type": ctype,
                    "vendor_id": vid,
                    "product_id": pid,
                    "counterparty_id": counterparty,
                })
        except httpx.RequestError as exc:
            self._log_line(f"[red]HTTP error: {_e(exc)}[/]")

    def _log_control_response(self, action: str, resp) -> None:
        try:
            body = resp.json()
        except Exception:
            body = {}
        effect = body.get("effect", "")
        mode = body.get("run_mode", "")
        reason = body.get("rejection_reason")
        if reason:
            self._log_line(f"[red]{_e(action)}[/] effect={_e(effect)} run_mode={_e(mode)} "
                           f"reason={_e(reason)}")
        else:
            self._log_line(f"[cyan]{_e(action)}[/] effect={_e(effect)} run_mode={_e(mode)}")

    async def on_unmount(self) -> None:
        await self._http.aclose()

    # Keyboard actions (spec 60 §Accessibility).

    def action_focus_log(self) -> None:
        try:
            self.query_one("#event-log", RichLog).focus()
        except Exception:
            pass

    def action_focus_controls(self) -> None:
        try:
            self.query_one("#btn-resume", Button).focus()
        except Exception:
            pass

    async def action_resume(self) -> None:
        try:
            r = await self._http.post("/control/resume")
            self._log_control_response("resume", r)
        except httpx.RequestError as exc:
            self._log_line(f"[red]HTTP error: {_e(exc)}[/]")

    async def action_pause(self) -> None:
        try:
            r = await self._http.post("/control/pause")
            self._log_control_response("pause", r)
        except httpx.RequestError as exc:
            self._log_line(f"[red]HTTP error: {_e(exc)}[/]")

    async def action_next_day(self) -> None:
        try:
            r = await self._http.post("/control/next_day")
            self._log_control_response("next_day", r)
        except httpx.RequestError as exc:
            self._log_line(f"[red]HTTP error: {_e(exc)}[/]")

    def _switch_tab(self, tab_id: str) -> None:
        try:
            tabs = self.query_one("#tabs", TabbedContent)
            tabs.active = tab_id
        except Exception:
            pass

    def action_view_world(self) -> None:
        self._switch_tab("tab-world")

    def action_view_pipeline(self) -> None:
        self._switch_tab("tab-pipeline")

    def action_view_books(self) -> None:
        self._switch_tab("tab-books")

    def action_view_accounts(self) -> None:
        self._switch_tab("tab-accounts")

    def action_view_obligations(self) -> None:
        self._switch_tab("tab-obligations")

    def action_view_messages(self) -> None:
        self._switch_tab("tab-messages")

    def action_view_logs(self) -> None:
        self._switch_tab("tab-logs")

    async def action_shutdown_server(self) -> None:
        try:
            r = await self._http.post("/control/shutdown")
            self._log_control_response("shutdown", r)
        except httpx.RequestError as exc:
            self._log_line(f"[red]HTTP error: {_e(exc)}[/]")

    def action_exit_client(self) -> None:
        """Leave the TUI and return the operator to the terminal prompt.

        Spec 12 §Exit client / 60 §Text client exit / 51 §Client session exit:
        this is a client-session action, not a control-plane command. It must
        not request reload or shutdown; the simulation keeps running so a later
        TUI session can reconnect. It must work in every run mode, including
        `shutting_down` and `offline`, which is why it never touches HTTP and
        never checks server state.
        """
        # Stop the SSE worker from scheduling another reconnect while the app
        # tears down (also wakes it out of a retry wait). App.exit() cancels
        # the workers and the interval timer; on_unmount closes the HTTP
        # client. Textual restores the terminal.
        self._exiting = True
        self._offline = True
        self._reconnect_wake.set()
        self._log_line("[dim]exit_client[/] leaving TUI; server left running")
        self.exit(return_code=0)

    def action_reconnect_client(self) -> None:
        """Operator-requested connection attempt (spec 52 §Manual reconnect).

        Client-local (spec 51 §Client session reconnect): only re-opens
        `/events` and re-reads `/snapshot`; sends no control command.

        - Available while offline (retries halted) and while waiting between
          automatic retries, where it skips the remaining wait.
        - No-op while the stream is live or an attempt is already in flight,
          so the client never holds more than one stream or retry loop.
        - Resets the retry count and backoff; if the attempt fails the
          automatic policy resumes with that fresh budget.
        """
        if self._exiting:
            return
        if self._stream_live:
            self._log_line("[dim]reconnect[/] ignored: event stream already live")
            return
        if self._connecting:
            self._log_line("[dim]reconnect[/] ignored: connection attempt already in progress")
            return
        self._log_line(f"[cyan]reconnect[/] requested by operator ({_e(self.base_url)}/events); "
                       "retry budget reset")
        self._reconnect_attempts_since_shutdown = 0
        self._backoff_s = 1.0
        self._manual_attempt = True
        handle = self._sse_worker_handle
        if handle is not None and not handle.is_finished:
            # Worker is waiting out a retry delay: skip the remaining wait.
            self._reconnect_wake.set()
        else:
            # Worker exited into the offline state: start the single worker again.
            self._start_sse_worker()

    def _pick_copy_target(self) -> "RichLog | None":
        """Pick which RichLog to copy from (focused log, else active-tab log)."""
        focused = self.focused
        if isinstance(focused, RichLog):
            return focused
        active = self._active_section()
        tab_log = {
            "tab-logs": "event-log",
            "tab-pipeline": "pipeline-log",
            "tab-books": "books-log",
            "tab-accounts": "accounts-log",
        }.get(active, "event-log")
        for lid in (tab_log, "event-log", "pipeline-log", "books-log", "accounts-log"):
            try:
                return self.query_one(f"#{lid}", RichLog)
            except Exception:
                continue
        return None

    @staticmethod
    def _log_to_plain_text(target: "RichLog") -> str:
        """Collect the RichLog's text content as plain text, one line per entry.

        RichLog defers write() until the widget is sized — so a log in an
        inactive tab holds its lines in `_deferred_renders` and `lines` stays
        empty. Copy covers what the client holds (spec 60 §Copy), so the
        deferred buffer is read when nothing has been rendered yet.
        """
        # Prefer already-rendered strips (they carry the actual displayed text).
        rendered = []
        for strip in getattr(target, "lines", []) or []:
            text = getattr(strip, "text", None)
            rendered.append(text if text is not None else str(strip))
        if rendered:
            return "\n".join(rendered)
        # Fallback: read the deferred write queue as plain text.
        deferred = []
        for dr in getattr(target, "_deferred_renders", []) or []:
            content = getattr(dr, "content", None)
            if content is None:
                continue
            if isinstance(content, str):
                try:
                    deferred.append(Text.from_markup(content).plain)
                except Exception:
                    deferred.append(content)
            elif isinstance(content, Text):
                deferred.append(content.plain)
            else:
                deferred.append(str(content))
        return "\n".join(deferred)

    def action_copy_focused_log(self) -> None:
        """Copy the focused log's line selection (or full content) to clipboard.

        Ctrl+C copy priority (spec 60 §Accessibility: operator workflows remain
        keyboard-reachable):

          1. `SelectableRichLog.copy_text()` — precise line-range selection
             the operator picked with Up/Down + Shift+Up/Down (the ordinary
             case: "copy just THIS line please").
          2. The widget's mouse-driven `text_selection` if any — only fires on
             widgets whose container actually delivers drag-as-selection
             events; `ScrollableContainer`-rooted widgets usually don't, which
             is exactly why we added the keyboard line cursor.
          3. Full log buffer — last-resort dump. Operator probably wanted a
             single line; log which was used so they can retry with a
             selection.
        """
        target = self._pick_copy_target()
        if target is None:
            return
        text = ""
        mode = "empty"
        # 1. Keyboard-driven line selection on our custom widget.
        copy_text = getattr(target, "copy_text", None)
        if callable(copy_text):
            try:
                picked = copy_text()
                if picked:
                    text = picked
                    mode = "selection"
            except Exception:
                pass
        # 2. Generic widget text_selection (mouse-drag selection).
        if not text:
            try:
                selection = target.text_selection
                if selection is not None:
                    text = target.get_selection(selection) or ""
                    if text:
                        mode = "mouse-selection"
            except Exception:
                text = ""
        # 3. Whole log.
        if not text:
            text = self._log_to_plain_text(target)
            if text:
                mode = "full-log"
        if not text:
            return
        try:
            self.copy_to_clipboard(text)
        except Exception:
            return
        self._log_line(
            f"[dim]copied {len(text)} chars from #{_e(target.id)} "
            f"({mode}) to clipboard[/]"
        )


# ------------------------------------------------------------------ entrypoint

def _positive_int(text: str) -> int:
    """argparse type for `--history-ticks` / `--history-max-lines`: an integer
    >= 1. Anything else is a usage error (spec 60 §Depth)."""
    try:
        value = int(text)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError(f"expected an integer >= 1, got {text!r}")
    if value < 1:
        raise argparse.ArgumentTypeError(f"expected an integer >= 1, got {text!r}")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Payments Mogul TUI Client")
    parser.add_argument("--url", default=BASE_URL, help="Engine base URL")
    parser.add_argument(
        "--history-ticks", type=_positive_int, default=None,
        metavar="N",
        help=("depth of the history window in ticks (integer >= 1; default: the "
              "server's debug_history_default_ticks from the snapshot; a depth above "
              "its debug_history_max_ticks is clamped); entries of ticks older than N "
              "are dropped"),
    )
    parser.add_argument(
        "--history-max-lines", type=_positive_int, default=DEFAULT_HISTORY_MAX_LINES,
        metavar="N",
        help=(f"line cap per list (integer >= 1, default {DEFAULT_HISTORY_MAX_LINES}); "
              f"the oldest lines go first when the cap is reached"),
    )
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    return build_parser().parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    MogulApp(base_url=args.url,
             history_ticks=args.history_ticks,
             history_max_lines=args.history_max_lines).run()


if __name__ == "__main__":
    main()
