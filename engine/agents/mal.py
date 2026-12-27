"""MarketAtLarge — the built-in `MAL` terminal sink (spec 31 §Stage 4 and
§Stage 5 contracts, spec 11 §MAL, ADR-0005 decisions 6, 29, 33 and 42).

`MAL` (Market At Large) stands in for everything on the transacting side that
the scenario does not simulate. It is a Mesa agent, exactly one per world,
iterated after the vendors and before the Pops; its own turn does nothing.
Each Pop hands it the spend it absorbs at the end of its own `Transact()`
(`AbsorbFromPop`): the needs no channel serves, and its share of wallet of
every matched need (ADR-0005 decision 31). `MAL` plugs into nothing: no
channel, no route, no spend event.

Stage 5 (decision 42): absorption is a settlement demand, creditor `MAL`,
debtor the Pop. `MAL` receives the payment in a built-in sink container and
holds no share of population any more.

`MAL` is not a vendor: it owns no products, has no gates, is addressed by no
control command, and draws no random number.
"""

from __future__ import annotations

from typing import Optional

import mesa

from engine.config.models import MalConfig
from engine.numeric import round_amount, round_count


# Spec 50 §Stage 4 runtime reason codes: the outcome reason of spend absorbed by MAL.
REASON_OK_MAL_ABSORBED = "OK_MAL_ABSORBED"
# Spec 52 §Stage 4: the `intent_kind` of an absorbed-spend outcome. It is not a
# root intent id: no intent is emitted (spec 33 §Stage 4, §Stage 5).
ABSORB_INTENT_KIND = "Absorb"


class MarketAtLarge(mesa.Agent):
    def __init__(self, model: mesa.Model, cfg: MalConfig) -> None:
        super().__init__(model)
        self.mal_id: str = cfg.mal_id
        self.mal_label: str = cfg.mal_label
        # Cumulative counters, in total and per Pop (spec 31 §MarketAtLarge).
        self.absorbed_txn_count: float = 0.0
        self.absorbed_amount: float = 0.0
        self.absorbed_by_pop: dict[str, dict[str, float]] = {}
        # The committed tick's counters (spec 52 §Stage 4 `mal` object).
        self.tick_absorbed_txn_count: float = 0.0
        self.tick_absorbed_amount: float = 0.0
        # Spec 33 §Stage 5: the built-in sink container that receives the
        # settlement of absorbed spend. Bound by the executor.
        self._store = None
        self._container_ref: Optional[str] = None

    # ------------------------------------------------------------------ Mesa tick entrypoints

    def Onboard(self) -> None:
        """Does nothing: `MAL` holds no population (spec 31 §Stage 5)."""

    def Transact(self) -> None:
        """Does nothing: absorption happens inside each Pop's `Transact()`."""

    def begin_tick(self) -> None:
        """Reset the committed-tick counters. Called by the model at the top of
        `step()`; `MAL` has no tick phase of its own."""
        self.tick_absorbed_txn_count = 0.0
        self.tick_absorbed_amount = 0.0

    # ------------------------------------------------------------------ container

    def bind_store(self, store, container_ref: str) -> None:
        self._store = store
        self._container_ref = container_ref

    @property
    def container_balance(self) -> float:
        """The balance of `MAL`'s sink container: absorbed spend whose
        settlement demand has been paid."""
        if self._store is None or self._container_ref is None:
            return 0.0
        return self._store.balance(self.mal_id, self._container_ref)

    # ------------------------------------------------------------------ absorption

    def AbsorbFromPop(self, pop_id: str, txn_count: float, amount: float) -> None:
        """Spec 31 §Stage 5 §MarketAtLarge: accept the quantity and add it to
        the counters. No gate, no friction, no random draw. The settlement
        demand that moves the money is accrued by the Pop's pass through the
        executor (spec 33 §Stage 5)."""
        self.absorbed_txn_count += txn_count
        self.absorbed_amount += amount
        self.tick_absorbed_txn_count += txn_count
        self.tick_absorbed_amount += amount
        row = self.absorbed_by_pop.setdefault(pop_id, {"absorbed_txn_count": 0.0, "absorbed_amount": 0.0})
        row["absorbed_txn_count"] += txn_count
        row["absorbed_amount"] += amount

    # ------------------------------------------------------------------ snapshot

    def snapshot(self,
                 count_mode: str = "half_up",
                 amount_scale_dp: int = 2,
                 amount_mode: str = "half_up") -> dict:
        """Spec 52 §Stage 4 and §Stage 5: `mal_id`, `mal_label`, cumulative
        absorbed count and amount, the same two for the committed tick, the
        sink container balance, and per-Pop rows. No population share."""
        return {
            "mal_id": self.mal_id,
            "mal_label": self.mal_label,
            "absorbed_txn_count": round_count(self.absorbed_txn_count, count_mode),
            "absorbed_amount": round_amount(self.absorbed_amount, amount_scale_dp, amount_mode),
            "tick_absorbed_txn_count": round_count(self.tick_absorbed_txn_count, count_mode),
            "tick_absorbed_amount": round_amount(self.tick_absorbed_amount, amount_scale_dp, amount_mode),
            "container_balance": round_amount(self.container_balance, amount_scale_dp, amount_mode),
            "pops": {
                pop_id: {
                    "absorbed_txn_count": round_count(row["absorbed_txn_count"], count_mode),
                    "absorbed_amount": round_amount(row["absorbed_amount"], amount_scale_dp, amount_mode),
                }
                for pop_id, row in sorted(self.absorbed_by_pop.items())
            },
        }
