"""Labeled fields for the details pane (spec 97 §Editor UI, ADR-0012 decision 21).

Inspect and Edit both show the same labeled fields for the selected vendor,
product, Pop, link, profile, fee, demand, container or ledger. The raw
analysis payload (`attrs`) is a collapsed secondary view, never the main
content. In Edit, each editable field names the operation and argument that
changes it, so the form previews one operation or a small batch.

CONTRACT (the REST route `GET /session/{id}/inspect` returns this; the UI
renders it without knowing the schema):

    inspect_node(session, node_id) -> {
      "ok": True,
      "node_id": str,              # the analysis node id that was asked for
      "kind": str,                 # vendor | product | pop | pipeline_profile | region |
                                   # calendar | pv_fee | pv_settlement_demand | pv_ledger |
                                   # pv_container | pv_intent | pv_destination | pv_posting |
                                   # pv_transfer | pv_settlement_policy | product_link |
                                   # channel_link | ...
      "id": str,                   # the authored id (vendor_id, product_id, fee_id, ...)
      "title": str,                # label for the pane header
      "shape": None | {"kit": str, "label": str, "why": str},
                                   # the kit party shape this entity has (Inspect names
                                   # kits as recognisable shapes); decided from the
                                   # product class and the structure, never from an id
      "sections": [
        {"title": str,
         "fields": [
           {"key": str,            # the config key, e.g. "product_label"
            "label": str,          # human label, e.g. "Label"
            "value": Any,          # the authored value (None when not authored)
            "type": str,           # string | number | integer | boolean | money | enum |
                                   # ref | list | object
            "options": [..] | None,     # for enum / ref: the allowed values
            "path": str,           # document path of the field
            "edit": None | {"op": str, "arg": str, "args": {..}},
                                   # the operation that changes this field: `args` holds
                                   # the id arguments, `arg` the argument the new value
                                   # goes in. None for a read-only field.
            "help": str | None}
         ],
         "rows": None | [ {"title": str, "node_id": str | None, "fields": [..same..],
                           "actions": [..same as below..]} ]
                                   # repeated sub-entities (links, needs, openings, claims)
        }
      ],
      "actions": [                 # Edit actions offered for this entity
        {"label": str, "op": str, "args": {..prefilled id arguments..},
         "kind": "create" | "update" | "delete" | "rename" | "clone" | "kit"}
      ],
      "raw": {..}                  # the analysis node attrs, for the collapsed view
    }

A node id the document does not have raises `EditorError(404, ...)`.
"""

from __future__ import annotations

from typing import Any

from engine.world_builder.editor.errors import EditorError


def inspect_node(session: Any, node_id: str) -> dict[str, Any]:
    raise EditorError(501, "not_implemented", "inspect_node is not implemented yet")
