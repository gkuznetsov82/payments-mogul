"""MarketAtLarge — the built-in `MAL` terminal sink (spec 31 §Stage 4
contracts, spec 11 §MAL, ADR-0005 decisions 6, 29 and 30).

`MAL` (Market At Large) stands in for everything on the transacting side that
the scenario does not simulate. It is a Mesa agent, exactly one per world,
iterated after the vendors and before the Pops; its own turn does nothing.
Each Pop hands it the spend of the population that is not on a resolved
instrument at the end of its own `Transact()` (`AbsorbFromPop`), and that
money leaves the world: `MAL` plugs into nothing, so no pipeline intent,
fee, posting or transfer follows (spec 33 §Stage 4).

`MAL` is not a vendor: it owns no products, has no gates, is addressed by no
control command, and draws no random number.
"""

from __future__ import annotations

import mesa

from engine.config.models import MalConfig
from engine.numeric import round_amount, round_count


# Spec 50 §Stage 4 runtime reason codes: the outcome reason of spend absorbed by MAL.
REASON_OK_MAL_ABSORBED = "OK_MAL_ABSORBED"
# Spec 52 §Stage 4: the `intent_kind` of an absorbed-spend outcome. It is not a
# root intent id: no intent is emitted (spec 33 §Stage 4).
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

    # ------------------------------------------------------------------ Mesa tick entrypoints

    def Onboard(self) -> None:
        """Does nothing: population leaves `MAL` only when a Pop onboards to a
        resolved instrument, and nothing returns it (spec 31 §Stage 4)."""

    def Transact(self) -> None:
        """Does nothing: absorption happens inside each Pop's `Transact()`."""

    def begin_tick(self) -> None:
        """Reset the committed-tick counters. Called by the model at the top of
        `step()`; `MAL` has no tick phase of its own."""
        self.tick_absorbed_txn_count = 0.0
        self.tick_absorbed_amount = 0.0

    # ------------------------------------------------------------------ absorption

    def AbsorbFromPop(self, pop_id: str, pop_count: float, txn_count: float, amount: float) -> None:
        """Spec 31 §Stage 4 §MarketAtLarge: accept the full quantity and add it
        to the counters. No gate, no friction, no random draw. `pop_count` is
        the Pop's population on `MAL` at the time of the call; it is part of
        the contract's signature and is not stored (population on `MAL` is
        derived from the Pops, never kept here)."""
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
        """Spec 52 §Stage 4: `mal_id`, `mal_label`, cumulative absorbed count and
        amount, the same two for the committed tick, plus the population on
        `MAL` and its share of all Pops (spec 60 §View A, Stage 4 row)."""
        pops = getattr(self.model, "pops", {})
        pop_total = sum(int(p.pop_count) for p in pops.values())
        mal_count = sum(p.mal_count for p in pops.values())
        return {
            "mal_id": self.mal_id,
            "mal_label": self.mal_label,
            "absorbed_txn_count": round_count(self.absorbed_txn_count, count_mode),
            "absorbed_amount": round_amount(self.absorbed_amount, amount_scale_dp, amount_mode),
            "tick_absorbed_txn_count": round_count(self.tick_absorbed_txn_count, count_mode),
            "tick_absorbed_amount": round_amount(self.tick_absorbed_amount, amount_scale_dp, amount_mode),
            "mal_count": round_count(mal_count, count_mode),
            "pop_count": pop_total,
            "population_share": (mal_count / pop_total) if pop_total > 0 else 0.0,
            "pops": {
                pop_id: {
                    "absorbed_txn_count": round_count(row["absorbed_txn_count"], count_mode),
                    "absorbed_amount": round_amount(row["absorbed_amount"], amount_scale_dp, amount_mode),
                }
                for pop_id, row in sorted(self.absorbed_by_pop.items())
            },
        }
