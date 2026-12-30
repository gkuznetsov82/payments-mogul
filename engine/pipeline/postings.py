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


class LedgerBalanceStore:
    """Balance of every ledger row since the world opened, keyed
    `(product_id, ledger_ref, holder_id)`. `holder_id` is None for a
    product-wide ledger. A posting lowers its source row and raises its
    destination row by the posted amount; a row not yet posted to is `0`.

    The store is simulation state: the instrument reads its holder's
    `customer_funds` row as the balance the holder can still use. It holds
    posted amounts only (what `posting_entry_event` carried), so a row
    equals the opening amount plus the net of its postings."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str, str | None], float] = {}

    def open_row(self, product_id: str, ledger_ref: str, holder_id: str | None,
                 amount: float) -> None:
        self._rows[(product_id, ledger_ref, holder_id)] = float(amount)

    def balance(self, product_id: str, ledger_ref: str, holder_id: str | None = None) -> float:
        return self._rows.get((product_id, ledger_ref, holder_id), 0.0)

    def post(self, product_id: str, source: tuple[str, str | None],
             destination: tuple[str, str | None], amount: float) -> None:
        src = (product_id, source[0], source[1])
        dst = (product_id, destination[0], destination[1])
        self._rows[src] = self._rows.get(src, 0.0) - float(amount)
        self._rows[dst] = self._rows.get(dst, 0.0) + float(amount)
