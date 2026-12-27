"""Event history store (ADR-0006 Stage 2; spec 30 §Event history store, spec 52
§Event history, spec 51 §Event history query).

One record per event emitted on the realtime stream, with its whole payload:
`seq`, `tick_id`, `event` and `data`. The store is embedded (SQLite, in
memory), belongs to one world generation and is emptied when a new world is
initialized. It keeps the in-progress tick and the last
`simulation.debug_history_max_ticks` committed ticks; older records are
removed at tick commit (`prune`).

Determinism: the store is written from emitted events and read by the API.
Nothing in the simulation reads it.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Iterable, Optional

# Stream events that are never recorded (spec 52 §History store).
UNRECORDED_EVENTS: frozenset[str] = frozenset({
    "state_snapshot",
    "server_shutdown",
    "world_restarting",
    "world_restarted",
    "world_restart_failed",
})

# Query limits (spec 51 §Event history query).
DEFAULT_LIMIT = 500
MAX_LIMIT = 5000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY,
    tick_id INTEGER NOT NULL,
    event TEXT NOT NULL,
    product_id TEXT,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_events_tick ON events(tick_id);
CREATE INDEX IF NOT EXISTS ix_events_event ON events(event);
CREATE INDEX IF NOT EXISTS ix_events_product ON events(product_id);
"""


@dataclass(frozen=True)
class HistoryPage:
    """One page of `GET /history/events` (spec 51 §Event history query)."""
    retained_from_tick: Optional[int]
    retained_to_tick: Optional[int]
    events: list[dict]
    next_after_seq: Optional[int]


class EventHistoryStore:
    """In-memory SQLite store of stream events, paged and filtered by `seq`,
    tick range, event name and payload `product_id`."""

    def __init__(self) -> None:
        self._conn = sqlite3.connect(":memory:", check_same_thread=False,
                                     isolation_level=None)
        self._conn.executescript(_SCHEMA)
        self._count = 0

    # ------------------------------------------------------------------ writes

    def record(self, seq: int, tick_id: int, event: str, data: dict) -> None:
        """Record one emitted event with its whole payload, unchanged. The
        payload is kept as JSON: what the stream sends for that `seq`."""
        product_id = data.get("product_id") if isinstance(data, dict) else None
        if product_id is not None and not isinstance(product_id, str):
            product_id = str(product_id)
        self._conn.execute(
            "INSERT INTO events (seq, tick_id, event, product_id, data) VALUES (?,?,?,?,?)",
            (seq, tick_id, event, product_id, json.dumps(data)),
        )
        self._count += 1

    def prune(self, cutoff_tick: int) -> int:
        """Remove every record of a tick `<= cutoff_tick` (spec 52 §History
        store, retention). Returns the number of records removed."""
        cur = self._conn.execute("DELETE FROM events WHERE tick_id <= ?", (cutoff_tick,))
        removed = cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else 0
        self._count -= removed
        return removed

    def clear(self) -> None:
        """Empty the store: a new world generation starts (spec 52)."""
        self._conn.execute("DELETE FROM events")
        self._count = 0

    def close(self) -> None:
        self._conn.close()

    # ------------------------------------------------------------------ reads

    def __len__(self) -> int:
        return self._count

    def retained_range(self) -> tuple[Optional[int], Optional[int]]:
        """The lowest and highest tick that have a record; `(None, None)` when
        the store is empty."""
        row = self._conn.execute("SELECT MIN(tick_id), MAX(tick_id) FROM events").fetchone()
        if row is None or row[0] is None:
            return None, None
        return int(row[0]), int(row[1])

    def query(self,
              *,
              from_tick: Optional[int] = None,
              to_tick: Optional[int] = None,
              events: Optional[Iterable[str]] = None,
              product_id: Optional[str] = None,
              after_seq: Optional[int] = None,
              limit: int = DEFAULT_LIMIT) -> HistoryPage:
        """Return at most `limit` records matching the filters, ordered by
        `seq` ascending, and the cursor for the next page (`None` when no
        record is left for this query). Parameter validation is the caller's
        (spec 51 lists the rejection reasons)."""
        where: list[str] = []
        params: list = []
        if from_tick is not None:
            where.append("tick_id >= ?")
            params.append(int(from_tick))
        if to_tick is not None:
            where.append("tick_id <= ?")
            params.append(int(to_tick))
        if events is not None:
            names = sorted({str(e) for e in events})
            if not names:
                where.append("0")
            else:
                where.append(f"event IN ({','.join('?' for _ in names)})")
                params.extend(names)
        if product_id is not None:
            where.append("product_id = ?")
            params.append(str(product_id))
        if after_seq is not None:
            where.append("seq > ?")
            params.append(int(after_seq))
        sql = "SELECT seq, tick_id, event, data FROM events"
        if where:
            sql += " WHERE " + " AND ".join(where)
        # One more row than the limit tells whether a next page exists.
        sql += " ORDER BY seq ASC LIMIT ?"
        params.append(int(limit) + 1)
        rows = self._conn.execute(sql, params).fetchall()
        has_more = len(rows) > limit
        rows = rows[:limit]
        out = [{"seq": int(seq), "tick_id": int(tick), "event": event,
                "data": json.loads(data)} for seq, tick, event, data in rows]
        retained_from, retained_to = self.retained_range()
        next_after_seq = out[-1]["seq"] if (has_more and out) else None
        return HistoryPage(retained_from_tick=retained_from,
                           retained_to_tick=retained_to,
                           events=out,
                           next_after_seq=next_after_seq)


# --------------------------------------------------------------------------- snapshot state


def _money_amount(value) -> float:
    """The numeric amount of a wire amount: a money object or a scalar."""
    if isinstance(value, dict):
        return float(value.get("amount") or 0.0)
    return float(value or 0.0)


def _money_currency(value) -> Optional[str]:
    if isinstance(value, dict):
        return value.get("currency")
    return None


@dataclass
class LedgerTotal:
    product_id: str
    ledger_ref: str
    path: str
    currency: Optional[str]
    net_amount: float = 0.0
    posting_count: int = 0


@dataclass
class MovementTotal:
    net_amount: float = 0.0
    movement_count: int = 0


class SnapshotAccumulator:
    """The state a new client cannot rebuild from a window (ADR-0006 decision
    14; spec 52 §Snapshot additions), accumulated from the emitted events of
    one world generation since tick 0:

    - open obligations: every payable invoice without a `paid` settlement,
      with the payload of its latest settlement;
    - ledger totals per `(product_id, ledger_ref)` from `posting_entry_event`;
    - movement totals per `(product_id, container path)` from every
      `value_transfer_event` whose status is not `failed`.
    """

    def __init__(self) -> None:
        self.obligations: dict[str, dict] = {}
        self.ledgers: dict[tuple[str, str], LedgerTotal] = {}
        self.movements: dict[tuple[str, str], MovementTotal] = {}

    def clear(self) -> None:
        self.obligations.clear()
        self.ledgers.clear()
        self.movements.clear()

    def on_event(self, event: str, data: dict) -> None:
        if event == "invoice_transaction_event":
            self._on_invoice(data)
        elif event == "settlement_resolution_event":
            self._on_resolution(data)
        elif event == "posting_entry_event":
            self._on_posting(data)
        elif event == "value_transfer_event":
            self._on_transfer(data)

    def _on_invoice(self, data: dict) -> None:
        invoice_id = data.get("invoice_id")
        if invoice_id is None or not data.get("payable", False):
            return
        entry = dict(data)
        entry["last_resolution"] = None
        self.obligations[str(invoice_id)] = entry

    def _on_resolution(self, data: dict) -> None:
        invoice_id = data.get("invoice_id")
        if invoice_id is None:
            return
        entry = self.obligations.get(str(invoice_id))
        if entry is None:
            return
        if data.get("final_status") == "paid":
            del self.obligations[str(invoice_id)]
            return
        entry["last_resolution"] = dict(data)

    def _on_posting(self, data: dict) -> None:
        product_id = str(data.get("product_id") or "")
        amount = _money_amount(data.get("amount"))
        currency = _money_currency(data.get("amount"))
        for ref_key, path_key, sign in (("destination_ledger_ref", "destination_ledger_path", 1.0),
                                        ("source_ledger_ref", "source_ledger_path", -1.0)):
            ref = data.get(ref_key)
            if ref is None:
                continue
            key = (product_id, str(ref))
            total = self.ledgers.get(key)
            if total is None:
                total = LedgerTotal(product_id=product_id, ledger_ref=str(ref),
                                    path=str(data.get(path_key) or ""), currency=currency)
                self.ledgers[key] = total
            total.net_amount += sign * amount
            total.posting_count += 1

    def _on_transfer(self, data: dict) -> None:
        if data.get("status") == "failed":
            return
        amount = _money_amount(data.get("amount"))
        owner = data.get("product_id")
        for pid_key, path_key, sign in (("destination_product_id", "destination_container_path", 1.0),
                                        ("source_product_id", "source_container_path", -1.0)):
            path = data.get(path_key)
            if path is None:
                continue
            key = (str(data.get(pid_key) or owner or ""), str(path))
            total = self.movements.get(key)
            if total is None:
                total = MovementTotal()
                self.movements[key] = total
            total.net_amount += sign * amount
            total.movement_count += 1

    def open_obligations(self, holds: Iterable[str]) -> list[dict]:
        """Open obligations in issue order, each with `on_hold` (spec 52)."""
        held = set(holds)
        out: list[dict] = []
        for invoice_id, entry in self.obligations.items():
            row = dict(entry)
            row["on_hold"] = invoice_id in held
            out.append(row)
        return out

    def ledger_totals(self) -> list[LedgerTotal]:
        return [self.ledgers[k] for k in sorted(self.ledgers)]

    def movement_total(self, product_id: str, path: str) -> MovementTotal:
        return self.movements.get((str(product_id), str(path)), MovementTotal())
