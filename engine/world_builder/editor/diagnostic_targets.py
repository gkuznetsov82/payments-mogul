"""Graph and form targets of validation diagnostics (spec 97 §Editor UI:
"Selecting a diagnostic still focuses the graph, and in Edit it also opens the
form field the diagnostic names when the location is known").

The loader's schema errors name their location as an index path, the way
Pydantic writes it: `world.pops.0.pop_count`,
`world.vendor_agents.1.products.0.onboarding_friction.min`,
`pipeline.pipeline_profiles.2.ledger_construction.0.normal_side`. The location
is exact, yet such a diagnostic carries no `node_id`, so the UI could not
select anything for it.

`enrich` adds, to every diagnostic whose path indexes into the draft:

- `field_path`: the same location in the path style of the entity pane
  (`inspect`) and of the preview diff, rows addressed by id:
  `world.pops[pop_x].pop_count`. The UI matches it against the `path` of the
  pane's fields.
- `node_id`: the analysis node of the vendor, product, Pop, region, calendar
  or profile the path indexes into, or of the pipeline rule inside a profile
  (ledger, container, intent, destination, posting, transfer, fee, demand,
  payment policy) when the analysis draws one. Only a node the analysis holds
  is named. A `node_id` the diagnostic already carries is not replaced, but
  for the party hint of a path with no index (below).
- `graph_view`: the view that node is drawn in (`topology` or `pipeline`).

A loader diagnostic whose path has no index and that `locate` finds no row
for keeps the node of the party its message names, when the report gave it
one (`validation.named_party_node`).

`path` itself is left as the loader wrote it. Nothing here validates: the
diagnostic's code, message and severity are the loader's.

Two rows of one list that carry the same id cannot be told apart by id: the
graph draws one node for both and the pane shows one of them. A path that
indexes into such a row, where the node is named from that id, gets no target
at all (the diagnostic keeps its `graph_view`, `node_id` stays null and no
`field_path` is given), since the target could be the other row.

A path with no index (`pipeline.pipeline_profiles[].posting_rules[]
.source_ledger_ref`, the form the loader's cross-entity checks use) names no
single row. For a reference the loader did not find (a code that ends in
`_NOT_FOUND` or `_MISSING`) the row is the one that holds the value the
message quotes, when exactly one row under the path does: see
`_Targets.locate`. Otherwise such a path gets no target.
"""

from __future__ import annotations

from typing import Any, Iterator, Optional

from engine.world_builder import analyze as an
from engine.world_builder.editor import inspect as inspect_mod
from engine.world_builder.editor.diff import _ROW_KEYS, _row_id

#: One row a path passes: `(list key, index, row, the list that holds it)`.
_Row = tuple[str, int, Any, list[Any]]

#: Lists of a profile whose rows the analysis draws as pipeline-view nodes, by
#: the kind `inspect` indexes them under. A nested list names its parent first.
_PV_ROWS: dict[tuple[str, ...], str] = {
    ("ledger_construction",): "pv_ledger",
    ("value_container_construction",): "pv_container",
    ("transaction_intents",): "pv_intent",
    ("transaction_intents", "destinations"): "pv_destination",
    ("posting_rules",): "pv_posting",
    ("asset_transfer_rules",): "pv_transfer",
    ("fee_sequences", "fees"): "pv_fee",
    ("settlement_demand_sequences", "settlement_demands"): "pv_settlement_demand",
    ("settlement_payment_policies",): "pv_settlement_policy",
}


def _is_index(token: str) -> bool:
    return token.isascii() and token.isdigit()


def _walk(doc: dict[str, Any], tokens: list[str]) -> tuple[str, list[_Row]]:
    """Follow an index path through the document.

    Returns the path in the pane's style, as far as the document holds it, and
    the rows passed on the way: `(list key, index, row, list)`. A last key the
    document does not hold (a required field that is missing) stays in the
    path, since that is where the field goes. The walk stops at the first
    token that names nothing: Pydantic appends its own words (a union member,
    a validator) to a location.
    """
    current: Any = doc
    path = ""
    base = ""           # the path of the mapping that holds the current list
    list_key: Optional[str] = None
    rows: list[_Row] = []
    for position, token in enumerate(tokens):
        if isinstance(current, dict):
            key: Any = token if token in current else None
            if key is None and _is_index(token) and int(token) in current:
                key = int(token)
            if key is None:
                if position == len(tokens) - 1:
                    path = f"{path}.{token}" if path else token
                break
            base, list_key = path, token
            path = f"{path}.{token}" if path else token
            current = current[key]
        elif isinstance(current, list) and _is_index(token) and int(token) < len(current):
            index = int(token)
            if list_key is not None:
                path = inspect_mod._at(base, list_key, current, index)
                rows.append((list_key, index, current[index], current))
            else:  # a list directly inside a list has no id to be addressed by
                path = f"{path}[{index}]"
            current = current[index]
            list_key = None
        else:
            break
    return path, rows


def _shares_its_id(row: _Row) -> bool:
    """Whether another row of the same list carries the id of this row."""
    list_key, _, entry, siblings = row
    row_id = _row_id(list_key, entry)
    return row_id is not None and sum(1 for other in siblings if _row_id(list_key, other) == row_id) > 1


def _node_rows(rows: list[_Row]) -> list[_Row]:
    """The rows whose ids name the node of a path: the first row it indexes
    into, and the product under it when that row is a vendor."""
    if len(rows) > 1 and (rows[0][0], rows[1][0]) == ("vendor_agents", "products"):
        return rows[:2]
    return rows[:1]


def _topology_node(rows: list[_Row], tokens: list[str]) -> Optional[str]:
    """The topology node id the path indexes into, built with the analysis'
    own id builders from the ids the rows carry."""
    if not rows:
        return None
    section = tokens[0]
    key, _, row, _ = rows[0]
    if not isinstance(row, dict):
        return None

    def named(mapping: Any, id_key: str) -> Optional[str]:
        value = mapping.get(id_key) if isinstance(mapping, dict) else None
        return value if isinstance(value, str) and value else None

    if section == "world" and key == "vendor_agents":
        vendor_id = named(row, "vendor_id")
        if vendor_id is None:
            return None
        if len(rows) > 1 and rows[1][0] == "products":
            product_id = named(rows[1][2], "product_id")
            if product_id is not None:
                return an._product_node_id(vendor_id, product_id)
        return an._vendor_node_id(vendor_id)
    if section == "world" and key == "pops":
        pop_id = named(row, "pop_id")
        return an._pop_node_id(pop_id) if pop_id is not None else None
    if section == "regions" and key == "regions":
        region_id = named(row, "region_id")
        return an._region_node_id(region_id) if region_id is not None else None
    if section == "calendars" and key == "calendars":
        calendar_id = named(row, "calendar_id")
        return an._calendar_node_id(calendar_id) if calendar_id is not None else None
    if section == "pipeline" and key == "pipeline_profiles":
        profile_id = named(row, "pipeline_profile_id")
        return an._profile_node_id(profile_id) if profile_id is not None else None
    return None


def _pipeline_node(rows: list[_Row], tokens: list[str],
                   pv_nodes: dict[tuple[Any, ...], str]) -> Optional[str]:
    """The pipeline-view node of the rule the path indexes into, if any."""
    if tokens[0] != "pipeline" or len(rows) < 2 or rows[0][0] != "pipeline_profiles":
        return None
    profile_index = rows[0][1]
    inner = rows[1:]
    # The deepest row the analysis draws wins: a destination before its intent.
    for depth in (2, 1):
        if len(inner) < depth:
            continue
        kind = _PV_ROWS.get(tuple(r[0] for r in inner[:depth]))
        if kind is None:
            continue
        node_id = pv_nodes.get((kind, profile_index, *(r[1] for r in inner[:depth])))
        if node_id is not None:
            return node_id
    return None


def _rows_of(node: Any, tokens: list[str], trail: tuple[Any, ...] = (),
             chain: tuple[tuple[str, Any], ...] = ()) -> Iterator[tuple[Any, ...]]:
    """Every row a path written with `[]` names: `(index path, rows passed, row)`."""
    if not tokens:
        yield trail, chain, node
        return
    listed = tokens[0].endswith("[]")
    key = tokens[0][:-2] if listed else tokens[0]
    child = node.get(key) if isinstance(node, dict) else None
    if not listed:
        yield from _rows_of(child, tokens[1:], trail + (key,), chain)
    elif isinstance(child, list):
        for index, row in enumerate(child):
            yield from _rows_of(row, tokens[1:], trail + (key, index), chain + ((key, row),))


def _quoted(message: str, text: str, start: int = 0) -> int:
    """Where the first quoted occurrence of `text` at or after `start` ends in
    the message, or -1 when it is not quoted there."""
    at = message.find(f"'{text}'", start)
    return -1 if at < 0 else at + len(text) + 2


def _named_depth(message: str, owners: list[str], value: Optional[str]) -> int:
    """How many of the rows that hold a row the message names: the ids of the
    holding rows, outermost first, quoted in that order. For a candidate the
    quoted value comes after them, each quote read once: a row whose value
    is the id of its own holder is not named by one quote of that id."""
    ends = [0]
    for owner in owners:
        end = _quoted(message, owner, ends[-1])
        if end < 0:
            break
        ends.append(end)
    if value is not None:
        while len(ends) > 1 and _quoted(message, value, ends[-1]) < 0:
            ends.pop()
    return len(ends) - 1


class _Targets:
    """Targets for the diagnostics of one draft."""

    def __init__(self, doc: dict[str, Any], analysis: dict[str, Any]) -> None:
        self.doc = doc
        self.analysis = analysis if isinstance(analysis, dict) else {}
        self._pv_nodes: Optional[dict[tuple[Any, ...], str]] = None
        graph = self.analysis.get("graph")
        nodes = graph.get("nodes") if isinstance(graph, dict) else None
        self._topology_ids = {n.get("id") for n in nodes or [] if isinstance(n, dict)}

    def pv_nodes(self) -> dict[tuple[Any, ...], str]:
        """`(kind, profile index, row index, ...)` to pipeline-view node id,
        from the index `inspect` builds, so the entity pane opens the same row."""
        if self._pv_nodes is None:
            index = inspect_mod._Inspector(self.doc, self.analysis).pv_index()
            located: dict[tuple[Any, ...], str] = {}
            for node_id, where in index.items():
                if all(isinstance(part, int) for part in where[1:]):
                    located.setdefault(tuple(where), node_id)
            self._pv_nodes = located
        return self._pv_nodes

    def target(self, path: Any) -> Optional[dict[str, Any]]:
        if not isinstance(path, str) or not path:
            return None
        tokens = path.split(".")
        if not any(_is_index(t) for t in tokens):
            return None
        field_path, rows = _walk(self.doc, tokens)
        if not rows:
            return None
        if any(_shares_its_id(row) for row in _node_rows(rows)):
            return None
        out: dict[str, Any] = {"field_path": field_path, "node_id": None, "graph_view": None}
        pv_node = _pipeline_node(rows, tokens, self.pv_nodes())
        if pv_node is not None and inspect_mod._find_node(self.analysis, pv_node) is not None:
            out.update(node_id=pv_node, graph_view="pipeline")
            return out
        node = _topology_node(rows, tokens)
        if node is not None and node in self._topology_ids:
            out.update(node_id=node, graph_view="topology")
        return out

    def locate(self, diagnostic: dict[str, Any]) -> Optional[str]:
        """The index path of the one row a path without an index means, or None.

        Only for a reference the loader did not find (a code that ends in
        `_NOT_FOUND` or `_MISSING`) whose path ends in a reference field: a
        key that is, or ends in, the id key of the rows of another list
        (`region_id` is the id of `regions`, `source_ledger_ref` ends in the
        id of `ledger_construction`).

        The candidates are the rows under the path whose value of that field
        is quoted in the loader's message. Whether the value resolves is not
        judged here: the loader said it does not, and the row it means holds
        the value it quotes, so that row is always a candidate. When the
        message names the rows that hold some rows under the path (the
        profile, the vendor and product, the Pop: their ids quoted outermost
        first, `_named_depth`), only the rows inside what it names most deeply
        are candidates. Exactly one candidate must be left; with none or
        several, nothing is named.
        """
        code, message, path = diagnostic.get("code"), diagnostic.get("message"), diagnostic.get("path")
        if not (isinstance(code, str) and code.endswith(("_NOT_FOUND", "_MISSING"))
                and isinstance(message, str) and isinstance(path, str)):
            return None
        *holders, field = path.split(".")
        lists = [token[:-2] for token in holders if token.endswith("[]")]
        # A row the loader names by its id (`transaction_intents[<id>]`) is not read here.
        if not lists or "[" in field or any("[" in token.removesuffix("[]") for token in holders):
            return None
        parts = field.split("_")
        endings = {"_".join(parts[start:]) for start in range(len(parts))}
        if not any(len(ids) == 1 and ids[0] in endings and key != lists[-1] for key, ids in _ROW_KEYS.items()):
            return None
        rows = []           # (index path, depth the message names, whether a candidate)
        for trail, chain, row in _rows_of(self.doc, holders):
            value = row.get(field) if isinstance(row, dict) else None
            quoted = isinstance(value, str) and _quoted(message, value) >= 0
            owners = []
            for position, (key, entry) in enumerate(chain):
                if position == len(chain) - 1 and field in _ROW_KEYS.get(key, ()):
                    continue        # a row whose id is the value itself
                row_id = _row_id(key, entry)
                if row_id:
                    owners.append(row_id)
            rows.append((trail, _named_depth(message, owners, value if quoted else None), quoted))
        if not rows:
            return None
        deepest = max(depth for _, depth, _ in rows)
        candidates = [trail for trail, depth, quoted in rows if quoted and depth == deepest]
        if len(candidates) != 1:
            return None
        return ".".join(str(token) for token in (*candidates[0], field))

    def of(self, diagnostic: dict[str, Any]) -> Optional[dict[str, Any]]:
        """The target of one diagnostic, from its path or, when the path has
        no index, from the one row `locate` finds. `located` says which."""
        path = diagnostic.get("path")
        located = isinstance(path, str) and "[]" in path
        if located:
            path = self.locate(diagnostic)
        target = self.target(path)
        if target is not None:
            target["located"] = located
        return target


def enrich(validation: Any, analysis: Any, doc: Any) -> None:
    """Add `field_path`, `node_id` and `graph_view` to the errors and warnings
    of a validation dict and of an analysis dict, in place.

    A diagnostic that already carries a `node_id` keeps it and its
    `graph_view`, with one exception: a loader diagnostic whose path has no
    index may carry the node of the party its message names
    (`validation.named_party_node`), and the one row `locate` finds for it
    is the exact location, so the node of that row replaces the party. A
    draft that does not parse has no locations to resolve.
    """
    if not isinstance(doc, dict):
        return
    targets = _Targets(doc, analysis if isinstance(analysis, dict) else {})
    for report in (validation, analysis):
        if not isinstance(report, dict):
            continue
        for bucket in ("errors", "warnings"):
            entries = report.get(bucket)
            for diagnostic in entries if isinstance(entries, list) else []:
                if not isinstance(diagnostic, dict):
                    continue
                try:
                    target = targets.of(diagnostic)
                except Exception:  # noqa: BLE001 - a target is a convenience, never a failure
                    target = None
                if target is None:
                    continue
                diagnostic["field_path"] = target["field_path"]
                if target["node_id"] is not None and (
                        diagnostic.get("node_id") is None or target["located"]):
                    diagnostic["node_id"] = target["node_id"]
                    diagnostic["graph_view"] = target["graph_view"]
