"""Field-level difference of two draft documents, and of two analysis graphs
(spec 97 §Session API: preview returns a field-level diff; ADR-0012 decision 6:
the graph difference).

List rows are addressed by their stable id when the row has one, so a path
reads `world.vendor_agents[vendor_x].products[prod_y].product_label` and does
not shift when a sibling is added or removed.
"""

from __future__ import annotations

from typing import Any, Optional

# The id key of the rows of each list, by the list's own key. A list whose
# rows carry a composite identity gives every key part.
_ROW_KEYS: dict[str, tuple[str, ...]] = {
    "vendor_agents": ("vendor_id",),
    "products": ("product_id",),
    "pops": ("pop_id",),
    "product_links": ("vendor_id", "product_id"),
    "channel_links": ("vendor_id", "product_id"),
    "spending_needs": ("geography", "category", "presence"),
    "served_needs": ("geography", "category", "presence"),
    "calendars": ("calendar_id",),
    "regions": ("region_id",),
    "pipeline_profiles": ("pipeline_profile_id",),
    "transaction_intents": ("intent_id",),
    "ledger_construction": ("ledger_ref",),
    "value_container_construction": ("container_ref",),
    "fee_sequences": ("sequence_id",),
    "fees": ("fee_id",),
    "settlement_demand_sequences": ("sequence_id",),
    "settlement_demands": ("settlement_demand_id",),
    "settlement_payment_policies": ("applies_to_category",),
    "ledger_value_container_map": ("ledger_ref",),
    "value_container_balances": ("container_ref",),
    "claims": ("claim_ref",),
    "deposit_opening_balances": ("holder_id", "claim_ref"),
    "frankfurter_sources": ("source_id",),
}


def _row_id(list_key: Optional[str], row: Any) -> Optional[str]:
    keys = _ROW_KEYS.get(list_key or "")
    if not keys or not isinstance(row, dict):
        return None
    parts = [row.get(k) for k in keys]
    if any(p is None for p in parts):
        return None
    return "/".join(str(p) for p in parts)


def _keyed(list_key: Optional[str], rows: list[Any]) -> Optional[dict[str, Any]]:
    """Rows by id, or None when the list cannot be addressed by id (no id key,
    a row without its id, or two rows with the same id)."""
    out: dict[str, Any] = {}
    for row in rows:
        rid = _row_id(list_key, row)
        if rid is None or rid in out:
            return None
        out[rid] = row
    return out


def diff_documents(before: Any, after: Any) -> list[dict[str, Any]]:
    """Every field that differs: `{path, change, before, after}` with `change`
    one of `added`, `removed`, `changed`."""
    out: list[dict[str, Any]] = []
    _walk(before, after, "", None, out)
    return out


def _entry(path: str, change: str, before: Any, after: Any) -> dict[str, Any]:
    return {"path": path or "(document)", "change": change, "before": before, "after": after}


def _walk(before: Any, after: Any, path: str, list_key: Optional[str], out: list[dict[str, Any]]) -> None:
    if isinstance(before, dict) and isinstance(after, dict):
        for key in before:
            sub = f"{path}.{key}" if path else str(key)
            if key not in after:
                out.append(_entry(sub, "removed", before[key], None))
            else:
                _walk(before[key], after[key], sub, str(key), out)
        for key in after:
            if key not in before:
                sub = f"{path}.{key}" if path else str(key)
                out.append(_entry(sub, "added", None, after[key]))
        return
    if isinstance(before, list) and isinstance(after, list):
        keyed_before = _keyed(list_key, before)
        keyed_after = _keyed(list_key, after)
        if keyed_before is not None and keyed_after is not None:
            for rid, row in keyed_before.items():
                sub = f"{path}[{rid}]"
                if rid not in keyed_after:
                    out.append(_entry(sub, "removed", row, None))
                else:
                    _walk(row, keyed_after[rid], sub, None, out)
            for rid, row in keyed_after.items():
                if rid not in keyed_before:
                    out.append(_entry(f"{path}[{rid}]", "added", None, row))
            return
        for i in range(max(len(before), len(after))):
            sub = f"{path}[{i}]"
            if i >= len(after):
                out.append(_entry(sub, "removed", before[i], None))
            elif i >= len(before):
                out.append(_entry(sub, "added", None, after[i]))
            else:
                _walk(before[i], after[i], sub, None, out)
        return
    if before != after or type(before) is not type(after):
        out.append(_entry(path, "changed", before, after))


def _edge_key(edge: dict[str, Any]) -> str:
    return f"{edge.get('source')}->{edge.get('target')}:{edge.get('kind')}"


def diff_graphs(before: Optional[dict[str, Any]], after: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Difference of the topology graphs of two analysis reports."""
    b = (before or {}).get("graph") or {}
    a = (after or {}).get("graph") or {}
    b_nodes = {n["id"]: n for n in b.get("nodes") or []}
    a_nodes = {n["id"]: n for n in a.get("nodes") or []}
    b_edges = {_edge_key(e) for e in b.get("edges") or []}
    a_edges = {_edge_key(e) for e in a.get("edges") or []}
    return {
        "nodes_added": sorted(i for i in a_nodes if i not in b_nodes),
        "nodes_removed": sorted(i for i in b_nodes if i not in a_nodes),
        "nodes_changed": sorted(i for i in a_nodes if i in b_nodes and a_nodes[i] != b_nodes[i]),
        "edges_added": sorted(a_edges - b_edges),
        "edges_removed": sorted(b_edges - a_edges),
    }
