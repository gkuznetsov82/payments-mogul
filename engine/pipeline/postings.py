"""PostingEntry — dual-entry accounting record (spec 33)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date as _date_t


@dataclass(frozen=True)
class PostingEntry:
    posting_id: str
    tick_id: int
    simulation_date: _date_t
    pipeline_profile_id: str
    product_id: str
    trigger_id: str             # intent or fee id
    source_ledger_ref: str
    destination_ledger_ref: str
    source_ledger_path: str     # role-expanded path
    destination_ledger_path: str
    amount: float
    currency: str
    value_date_policy: str
    resolved_value_date: _date_t
    status: str                 # "posted"


# Spec 31 §Holds, spec 33 §Available balance (ADR-0008 decisions 93, 94): the
# ledger an instrument keeps per holder and reads as the holder's balance.
# The spec names it as the contract, like `customer_funds_cash_container`.
CUSTOMER_FUNDS_LEDGER_REF = "customer_funds"


@dataclass
class LedgerRow:
    """One ledger row (spec 52 §Snapshot additions): a product-wide ledger
    is one row with `holder_id` None, a ledger whose path names
    `{ctx.holder}` is one row per holder."""
    product_id: str
    ledger_ref: str
    holder_id: str | None
    path: str
    currency: str | None
    opening_amount: float = 0.0
    balance: float = 0.0
    posting_count: int = 0


class LedgerBalanceStore:
    """Every ledger row since the world opened, keyed
    `(product_id, ledger_ref, holder_id)`. `holder_id` is None for a
    product-wide ledger. A posting lowers its source row and raises its
    destination row by the posted amount; a row not yet opened or posted to
    is `0` and is not listed.

    The store is simulation state: the instrument reads its holder's
    `customer_funds` row as the balance the holder can still use. It holds
    posted amounts only (what `posting_entry_event` carried), so a row
    equals its opening amount plus the net of its postings, and may be
    negative (spec 33 §Available balance). The snapshot `ledgers[]` is
    `rows()`."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str, str | None], LedgerRow] = {}

    def _row(self, product_id: str, ledger_ref: str, holder_id: str | None,
             path: str, currency: str | None) -> LedgerRow:
        key = (product_id, ledger_ref, holder_id)
        row = self._rows.get(key)
        if row is None:
            row = LedgerRow(product_id=product_id, ledger_ref=ledger_ref, holder_id=holder_id,
                            path=path, currency=currency)
            self._rows[key] = row
        return row

    def open_row(self, product_id: str, ledger_ref: str, holder_id: str | None,
                 amount: float, path: str = "", currency: str | None = None) -> None:
        row = self._row(product_id, ledger_ref, holder_id, path, currency)
        row.opening_amount = row.balance = float(amount)

    def balance(self, product_id: str, ledger_ref: str, holder_id: str | None = None) -> float:
        row = self._rows.get((product_id, ledger_ref, holder_id))
        return row.balance if row is not None else 0.0

    def post(self, entry: PostingEntry, source_holder_id: str | None,
             destination_holder_id: str | None) -> None:
        """Move the two rows of one emitted posting by its amount."""
        src = self._row(entry.product_id, entry.source_ledger_ref, source_holder_id,
                        entry.source_ledger_path, entry.currency)
        dst = self._row(entry.product_id, entry.destination_ledger_ref, destination_holder_id,
                        entry.destination_ledger_path, entry.currency)
        src.balance -= float(entry.amount)
        src.posting_count += 1
        dst.balance += float(entry.amount)
        dst.posting_count += 1

    def rows(self) -> list[LedgerRow]:
        """Every row, in `(product_id, ledger_ref, holder_id)` order, a
        product-wide row before the holder rows of the same ledger."""
        return [self._rows[k] for k in sorted(
            self._rows, key=lambda k: (k[0], k[1], k[2] is not None, k[2] or ""))]
