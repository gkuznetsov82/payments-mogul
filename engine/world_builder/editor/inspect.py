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
                                   # product class and the structure, never from an id;
                                   # `label` is the `shape` the kit registers, and an
                                   # entity whose kit registers none has no shape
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

    inspect_edge(session, source, target, kind) -> the same payload for a
    selected edge of the analysis graph. `kind` in the payload is
    `product_link` (edge kind `linked_to`), `channel_link` (`spends_at`),
    `role_binding`, `binds_profile`, `owns`, `in_region`, `uses_calendar` or
    `holds_claim_at`; any other edge the analysis holds answers with its
    attrs as labeled read-only fields. `node_id` is `<source>-><target>:<kind>`,
    the payload also carries `edge: {source, target, kind}`, and `raw` is the
    edge's attrs (`{"edges": [...]}` when several edges join the two ends, as
    several role bindings can).

How this module reads the document:

- Every value is read from `session.doc`, the parsed draft. The analysis is
  used only to find the node or edge that was asked for and for `raw`.
- A `path` has the form of the preview diff (`diff.diff_documents`):
  `world.vendor_agents[<vendor_id>].products[<product_id>].product_label`. A
  derived value has no path of its own: its path is the object it is computed
  from, then `#` and its key.
- An integer no float can hold (a long `0x...` scalar, say) is read as the
  text `int_text` gives, wherever the draft has it: no pane is refused for a
  number that cannot be formatted or computed with (`_showable`).
- An edit hint and an action are offered only when the live registry has the
  operation and declares every argument the hint uses. Nothing here names an
  operation the registry does not hold, and kits are looked up at call time.
- When an operation requires a companion argument beside the one being
  changed (the amount of an opening row when its currency changes, the other
  half of a claim ref), `edit.args` carries the companion's current value
  beside the id arguments.
- No party, product, container, fee or demand is recognised by its id or its
  name. A shape is decided from the product class and from structure: who
  binds whom through a contract role, what a profile declares.
"""

from __future__ import annotations

import copy
from typing import Any, Iterator, Optional

from engine.config import models as m
from engine.world_builder import analyze as an
from engine.world_builder.editor import document as d
from engine.world_builder.editor import registry
from engine.world_builder.editor.diff import _keyed, _row_id
from engine.world_builder.editor.errors import EditorError

# Product classes: contract tokens of chapter 40 (spec 31 §Product classes).
_SINK_CLASS = "SinkProduct"
_CHANNEL_CLASS = "SinkChannelProduct"
_PRODUCT_CLASSES = m.INSTRUMENT_PRODUCT_CLASSES + m.SINK_PRODUCT_CLASSES + (m.CUSTODIAN_PRODUCT_CLASS,)
_DEFAULT_AMOUNT_SCALE_DP = 2

#: Edge kinds of the analysis graph and the payload kind each one answers as.
_EDGE_KINDS = {
    "linked_to": "product_link",
    "spends_at": "channel_link",
    "role_binding": "role_binding",
    "binds_profile": "binds_profile",
    "owns": "owns",
    "in_region": "in_region",
    "uses_calendar": "uses_calendar",
    "holds_claim_at": "holds_claim_at",
}

_LABELS: dict[str, str] = {
    # vendors
    "vendor_id": "Vendor id",
    "vendor_label": "Label",
    "operational": "Operational",
    "region_id": "Region",
    # products
    "product_id": "Product id",
    "product_label": "Label",
    "product_class": "Class",
    "vendor": "Vendor",
    "pipeline_profile_id": "Pipeline profile",
    "default_product_role": "Default product role",
    "role": "Role",
    "selector": "Selector",
    "onboarding_friction": "Onboarding friction (min-max)",
    "transaction_friction": "Transaction friction (min-max)",
    "accepted_instrument_classes": "Accepted instrument classes",
    "message_pattern": "Message pattern",
    "capture_delay_days": "Capture delay (days)",
    "capture_rate": "Capture rate",
    "served_needs": "Served needs (whole list)",
    "coding_table": "Coding table (whole table)",
    "mcc": "MCC",
    "threeds_rate": "3DS rate",
    "balance_container_ref": "Balance container",
    "claim_ref": "Claim ref",
    "custodian_role": "Custodian role",
    "holder_id": "Holder",
    "container_ref": "Container",
    "opening_amount": "Opening amount",
    "currency": "Currency",
    # pops
    "pop_id": "Pop id",
    "pop_label": "Label",
    "pop_count": "Pop count (persons)",
    "daily_onboard": "Daily onboard rate",
    "daily_active": "Daily active rate",
    "daily_transact_amount": "Daily spend per active person",
    "refund_to_purchase_ratio": "Refund to purchase ratio",
    "daily_income": "Daily income per person",
    "custodian_product": "Custodian",
    "cash_share": "Cash share",
    "geography": "Geography",
    "category": "Category",
    "presence": "Presence",
    "share": "Share",
    "avg_ticket": "Average ticket",
    "known": "Known",
    "onboarded_count": "Onboarded count",
    "load_target_amount": "Load target per onboarded person",
    "loads_per_month": "Loads per month",
    "withdraws_per_month": "Withdraws per month",
    "opening_balance": "Opening balance",
    "daily_attrition": "Daily attrition",
    "spend_share": "Spend share",
    # calendars, regions
    "calendar_id": "Calendar",
    "label": "Label",
    "weekend_profile": "Weekend profile",
    "holiday_source_policy": "Holiday source policy",
    "non_working_overrides": "Non-working overrides",
    "holiday_sources": "Holiday sources",
    # pipeline
    "intent_id": "Intent id",
    "destinations": "Destinations (whole list)",
    "destination_role": "Destination role",
    "outgoing_intent_id": "Outgoing intent id",
    "value_date_policy": "Value date policy",
    "value_date_offset_days": "Value date offset (days)",
    "amount_basis": "Amount basis",
    "currency_mode": "Currency mode",
    "routing_completion_mode": "Routing completion mode",
    "source_volume_ratio": "Source volume ratio",
    "ledger_ref": "Ledger",
    "path_pattern": "Path pattern",
    "normal_side": "Normal side",
    "trigger_id": "Trigger",
    "trigger_ids": "Triggers",
    "source_ledger_ref": "Source ledger",
    "destination_ledger_ref": "Destination ledger",
    "source_container_ref": "Source container",
    "source_claim": "Source claim",
    "destination_container_ref": "Destination container",
    "destination_claim": "Destination claim",
    "sequence_id": "Sequence",
    "fee_id": "Fee id",
    "settlement_demand_id": "Settlement demand id",
    "beneficiary_role": "Beneficiary role",
    "beneficiary_product_role": "Beneficiary product role",
    "payer_role": "Payer role",
    "creditor_role": "Creditor role",
    "debtor_role": "Debtor role",
    "count_cost": "Cost per transaction",
    "amount_percentage": "Share of amount",
    "formula_ref": "Formula reference",
    "netting": "Netting",
    "non_payable_statement": "Non-payable statement",
    "allow_settlement_netting": "Allow settlement netting",
    "filter": "Filter",
    "invoice_issue_date_policy": "Invoice issue date policy",
    "invoice_issue_date_offset_days": "Invoice issue date offset (days)",
    "payment_due_date_policy": "Payment due date policy",
    "payment_due_date_offset_days": "Payment due date offset (days)",
    "settlement_value_date_policy": "Settlement value date policy",
    "settlement_value_date_offset_days": "Settlement value date offset (days)",
    "settlement_trigger_event": "Settlement trigger event",
    "applies_to_category": "Invoice category",
    "auto_pay_enabled": "Autopay",
    "hold_default": "Hold new invoices",
    "grace_ticks": "Grace (ticks)",
    "mapping_mode": "Mapping mode",
    "event_type": "Step type",
    "date_policy": "Step date policy",
    "date_offset_days": "Step date offset (days)",
    "text": "Text",
    "overdue_amount": "Overdue amount threshold",
    "penalty_fee_id": "Penalty fee id",
    "fixed_amount": "Fixed amount",
    "continue_while_unpaid": "Recurs while unpaid",
    "recurrence_date_policy": "Recurrence date policy",
    "recurrence_date_offset_days": "Recurrence date offset (days)",
    "recurrence_anchor": "Recurrence anchor",
}

#: Labels of the fields of a non-payment step that share a key with a fee driver.
_STEP_LABELS = {
    "amount_percentage": "Penalty share of the unpaid amount",
    "fixed_amount": "Penalty fixed amount",
}

_RENAME_HELP = "An id is not edited as a field: rename it with the rename action, which rewrites every reference."


# ============================================================ payload builders


def _label(key: str) -> str:
    return _LABELS.get(key) or key.replace("_", " ").capitalize()


def _schema_type(schema: Optional[dict[str, Any]]) -> Optional[str]:
    """The field type a declared operation argument has."""
    if not schema:
        return None
    if "enum" in schema:
        return "enum"
    if "anyOf" in schema:
        forms = [f for f in schema["anyOf"] if isinstance(f, dict)]
        scalar = any(f.get("type") == "number" for f in forms)
        money = any(f.get("type") == "object" and "amount" in (f.get("properties") or {}) for f in forms)
        return "money" if scalar and money else "object"
    declared = schema.get("type")
    if isinstance(declared, list):
        declared = declared[0] if declared else None
    return {
        "string": "string", "number": "number", "integer": "integer", "boolean": "boolean",
        "array": "list", "object": "object",
    }.get(declared)


def _schema_options(schema: Optional[dict[str, Any]]) -> Optional[list[Any]]:
    if not schema:
        return None
    if "enum" in schema:
        return list(schema["enum"])
    items = schema.get("items")
    if isinstance(items, dict) and "enum" in items:
        return list(items["enum"])
    return None


def _value_type(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "object"
    return "string"


def _edit(op: str, arg: str, **ids: Any) -> Optional[dict[str, Any]]:
    """The edit hint of a field, or None when the live registry does not hold
    the operation, the argument, or one of the addressing arguments."""
    spec = registry.get_spec(op)
    if spec is None or arg not in spec.params:
        return None
    args = {k: copy.deepcopy(v) for k, v in ids.items() if v is not None}
    if any(k not in spec.params for k in args):
        return None
    return {"op": op, "arg": arg, "args": args}


def _field(
    key: str,
    value: Any,
    path: str,
    *,
    label: Optional[str] = None,
    type: Optional[str] = None,  # noqa: A002 - the contract's own word
    options: Optional[list[Any]] = None,
    edit: Optional[dict[str, Any]] = None,
    help: Optional[str] = None,  # noqa: A002
) -> dict[str, Any]:
    """One labeled field. Type, options and help default to what the edit
    operation declares for the argument, so the form and the catalog agree."""
    schema: Optional[dict[str, Any]] = None
    if edit is not None:
        spec = registry.get_spec(edit["op"])
        schema = spec.params.get(edit["arg"]) if spec is not None else None
    if type is None:
        type = _schema_type(schema) or _value_type(value)
    if options is None:
        options = _schema_options(schema)
    if help is None and schema is not None:
        help = schema.get("description")
    return {
        "key": key,
        "label": label or _label(key),
        "value": copy.deepcopy(value),
        "type": type,
        "options": list(options) if options is not None else None,
        "path": path,
        "edit": edit,
        "help": help,
    }


def _id_field(key: str, value: Any, path: str, *, label: Optional[str] = None,
              help: Optional[str] = _RENAME_HELP) -> dict[str, Any]:  # noqa: A002
    return _field(key, value, path, label=label, type="string", help=help)


def _derived(key: str, label: str, value: Any, source_path: str, *, type: str,  # noqa: A002
             help: str) -> dict[str, Any]:  # noqa: A002
    """A read-only value computed from authored fields."""
    return _field(key, value, f"{source_path}#{key}", label=f"{label} (derived)", type=type, help=help)


def _action(label: str, op: str, kind: str, **args: Any) -> Optional[dict[str, Any]]:
    """An Edit action, or None when the live registry does not hold the
    operation or does not declare one of the prefilled arguments."""
    spec = registry.get_spec(op)
    if spec is None:
        return None
    given = {k: copy.deepcopy(v) for k, v in args.items() if v is not None}
    if any(k not in spec.params for k in given):
        return None
    return {"label": label, "op": op, "args": given, "kind": kind}


def _kit_shape(kit: str) -> Optional[str]:
    """The name of the shape a kit creates: the `shape` of its registration,
    looked up at call time. None for a kit that is not registered or that
    declares no shape; the registry is the only place a shape is named."""
    spec = registry.get_spec(kit)
    if spec is None or not spec.kit or not spec.shape:
        return None
    return spec.shape


def _kit_action(kit: str, **candidates: Any) -> Optional[dict[str, Any]]:
    """A kit action, labelled with the shape the kit declares. Only the
    candidate arguments the kit declares are prefilled. None when the kit is
    not registered or declares no shape."""
    label = _kit_shape(kit)
    spec = registry.get_spec(kit)
    if label is None or spec is None:
        return None
    given = {k: copy.deepcopy(v) for k, v in candidates.items() if v is not None and k in spec.params}
    return {"label": f"Kit: {label}", "op": kit, "args": given, "kind": "kit"}


def _actions(*items: Optional[dict[str, Any]]) -> list[dict[str, Any]]:
    return [a for a in items if a is not None]


def _section(title: str, fields: list[dict[str, Any]],
             rows: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    return {"title": title, "fields": fields, "rows": rows}


def _row(title: str, node_id: Optional[str], fields: list[dict[str, Any]],
         actions: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    return {"title": title, "node_id": node_id, "fields": fields, "actions": actions or []}


def _shape(kit: str, why: str) -> Optional[dict[str, Any]]:
    """The shape object of an entity that has the structure of `kit`. None
    when the kit is not registered or declares no shape."""
    label = _kit_shape(kit)
    if label is None:
        return None
    return {"kit": kit, "label": label, "why": why}


def _payload(node_id: str, kind: str, entity_id: Any, title: str, sections: list[dict[str, Any]],
             actions: list[dict[str, Any]], raw: Any, shape: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    return {
        "ok": True,
        "node_id": node_id,
        "kind": kind,
        "id": "" if entity_id is None else str(entity_id),
        "title": title,
        "shape": shape,
        "sections": sections,
        "actions": actions,
        "raw": copy.deepcopy(raw) if isinstance(raw, dict) else {},
    }


# ================================================================ doc reading


def _dicts(value: Any) -> list[tuple[int, dict[str, Any]]]:
    """The mapping rows of a list, with their positions."""
    if not isinstance(value, list):
        return []
    return [(i, row) for i, row in enumerate(value) if isinstance(row, dict)]


def _at(base: str, list_key: str, rows: Any, index: int) -> str:
    """Path of one row of a list, addressed as the preview diff addresses it:
    by its id when every row of the list has a distinct one, else by position."""
    prefix = f"{base}.{list_key}" if base else list_key
    if isinstance(rows, list) and _keyed(list_key, rows) is not None:
        return f"{prefix}[{_row_id(list_key, rows[index])}]"
    return f"{prefix}[{index}]"


def int_text(value: int) -> str:
    """A short text for an integer too large to be shown as a number.

    It carries the sign, the size in bits and the first and last 32 bits in
    hex, so two such integers of one size seldom read the same. Nothing here
    converts the integer to decimal digits, which Python refuses for an
    integer of more than a few thousand of them.
    """
    bits = value.bit_length()
    magnitude = abs(value)
    head = magnitude >> max(bits - 32, 0)
    return (f"<integer too large to show: {'-' if value < 0 else ''}0x{head:08x}...{magnitude & 0xFFFFFFFF:08x}, "
            f"{bits} bits; see the YAML text>")


def _beyond_float(value: Any) -> bool:
    """Whether the value is an integer no float can hold. Such an integer
    cannot be computed with here, and a longer one cannot even be written as
    digits: both are shown as text (`int_text`)."""
    if isinstance(value, bool) or not isinstance(value, int) or value.bit_length() < 1000:
        return False
    try:
        float(value)
    except OverflowError:
        return True
    return False


def _showable(doc: Any) -> Any:
    """The draft as the panes read it: the same object when every integer in
    it fits a float, else a copy in which each integer that does not is the
    text `int_text` gives, as a value, as a mapping key and inside a YAML set
    or pair. So no label, path or derived amount is ever formatted or computed
    from a number Python cannot format or convert."""
    pending: list[Any] = [doc]
    found = False
    while pending and not found:
        node = pending.pop()
        if isinstance(node, dict):
            found = any(_beyond_float(key) for key in node)
            pending.extend(node.values())
        elif isinstance(node, (list, tuple, set, frozenset)):
            pending.extend(node)
        else:
            found = _beyond_float(node)
    if not found:
        return doc

    def leaf(value: Any) -> Any:
        if isinstance(value, tuple):
            return tuple(leaf(item) for item in value)
        if isinstance(value, (set, frozenset)):
            return type(value)(leaf(item) for item in value)
        return int_text(value) if _beyond_float(value) else value

    root: list[Any] = [None]
    work: list[tuple[Any, Any, Any]] = [(doc, root, 0)]
    while work:
        source, parent, key = work.pop()
        if isinstance(source, dict):
            copied: Any = {}
            for name, child in source.items():
                name = leaf(name)
                copied[name] = None      # the key order of the draft is kept
                work.append((child, copied, name))
        elif isinstance(source, list):
            copied = [None] * len(source)
            work.extend((child, copied, index) for index, child in enumerate(source))
        else:
            copied = leaf(source)
        parent[key] = copied
    return root[0]


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value)
    except OverflowError:  # an integer no float holds is no number to compute with
        return None


def _amount(value: Any) -> float:
    """The number of a money-typed value (`document.money_amount`); zero for
    an amount no float holds."""
    try:
        return d.money_amount(value)
    except OverflowError:
        return 0.0


def _is_money_object(value: Any) -> bool:
    return isinstance(value, dict) and "amount" in value


class _Inspector:
    """Reads one draft document for one inspect call."""

    def __init__(self, doc: dict[str, Any], analysis: dict[str, Any]) -> None:
        self.doc = _showable(doc)
        self.analysis = analysis or {}
        self._pv: Optional[dict[str, tuple[Any, ...]]] = None

    # ------------------------------------------------------------ lookups

    def vendors(self) -> list[tuple[int, dict[str, Any]]]:
        return _dicts(d.vendors(self.doc))

    def pops(self) -> list[tuple[int, dict[str, Any]]]:
        return _dicts(d.pops(self.doc))

    def profiles(self) -> list[tuple[int, dict[str, Any]]]:
        return [(i, p) for i, p in _dicts(d.profiles(self.doc)) if p.get("pipeline_profile_id")]

    def regions(self) -> list[tuple[int, dict[str, Any]]]:
        return _dicts(self.doc.get("regions"))

    def calendars(self) -> list[tuple[int, dict[str, Any]]]:
        return _dicts(self.doc.get("calendars"))

    def products(self) -> Iterator[tuple[int, dict[str, Any], int, dict[str, Any]]]:
        for vi, vendor in self.vendors():
            for pi, product in _dicts(vendor.get("products")):
                yield vi, vendor, pi, product

    def vendor_path(self, vi: int) -> str:
        return _at("world", "vendor_agents", d.vendors(self.doc), vi)

    def product_path(self, vi: int, vendor: dict[str, Any], pi: int) -> str:
        return _at(self.vendor_path(vi), "products", vendor.get("products"), pi)

    def pop_path(self, index: int) -> str:
        return _at("world", "pops", d.pops(self.doc), index)

    def profile_path(self, index: int) -> str:
        return _at("pipeline", "pipeline_profiles", d.profiles(self.doc), index)

    def find_product(self, vendor_id: Any, product_id: Any) -> Optional[tuple[int, dict[str, Any], int, dict[str, Any]]]:
        for vi, vendor, pi, product in self.products():
            if product.get("product_id") != product_id:
                continue
            if vendor_id is not None and vendor.get("vendor_id") != vendor_id:
                continue
            return vi, vendor, pi, product
        return None

    def find_profile(self, profile_id: Any) -> Optional[tuple[int, dict[str, Any]]]:
        return next(((i, p) for i, p in self.profiles() if p.get("pipeline_profile_id") == profile_id), None)

    def profile_of(self, product: dict[str, Any]) -> Optional[tuple[int, dict[str, Any]]]:
        profile_id = product.get("pipeline_profile_id")
        return self.find_profile(profile_id) if profile_id else None

    def products_bound_to(self, profile_id: Any) -> list[tuple[int, dict[str, Any], int, dict[str, Any]]]:
        return [hit for hit in self.products() if hit[3].get("pipeline_profile_id") == profile_id]

    def role_target(self, vendor: dict[str, Any], product: dict[str, Any],
                    role: Any) -> Optional[tuple[int, dict[str, Any], int, dict[str, Any]]]:
        """The product a bound role of `product` names: `{product_id}` (with or
        without `agent_id`), `{local: true}` on the product itself is not a
        target, and `{agent_id}` alone names that vendor's only product."""
        selector = d.entity_roles(product).get(role) if isinstance(role, str) else None
        if not isinstance(selector, dict):
            return None
        agent_id, product_id = selector.get("agent_id"), selector.get("product_id")
        if product_id:
            return self.find_product(agent_id, product_id)
        if agent_id:
            owned = [hit for hit in self.products() if hit[1].get("vendor_id") == agent_id]
            return owned[0] if len(owned) == 1 else None
        return None

    def binding_node(self, selector: Any) -> Optional[str]:
        """The node a role selector is drawn to on the graph: a product for
        `{product_id}` (with or without `agent_id`), the vendor for
        `{agent_id}` alone, nothing for `{local: true}`."""
        if not isinstance(selector, dict) or selector.get("local"):
            return None
        agent_id, product_id = selector.get("agent_id"), selector.get("product_id")
        if product_id:
            hit = self.find_product(agent_id, product_id)
            if hit is None:
                return None
            return an._product_node_id(hit[1].get("vendor_id"), hit[3].get("product_id"))
        if agent_id and any(v.get("vendor_id") == agent_id for _, v in self.vendors()):
            return an._vendor_node_id(agent_id)
        return None

    def region_ids(self) -> list[Any]:
        return [r.get("region_id") for _, r in self.regions() if r.get("region_id")]

    def calendar_ids(self) -> list[Any]:
        return [c.get("calendar_id") for _, c in self.calendars() if c.get("calendar_id")]

    def profile_ids(self) -> list[Any]:
        return [p.get("pipeline_profile_id") for _, p in self.profiles()]

    def custodian_refs(self) -> list[dict[str, Any]]:
        return [
            {"vendor_id": vendor.get("vendor_id"), "product_id": product.get("product_id")}
            for _, vendor, _, product in self.products()
            if product.get("product_class") == m.CUSTODIAN_PRODUCT_CLASS
        ]

    def amount_scale_dp(self) -> int:
        simulation = self.doc.get("simulation")
        scale = simulation.get("amount_scale_dp") if isinstance(simulation, dict) else None
        if isinstance(scale, int) and not isinstance(scale, bool) and scale >= 0:
            return scale
        return _DEFAULT_AMOUNT_SCALE_DP

    # ---------------------------------------------------------------- shapes

    def product_shape(self, vendor: dict[str, Any], product: dict[str, Any]) -> Optional[dict[str, Any]]:
        """The kit party shape of a product, from its class and the structure
        around it (ADR-0012 decision 21). Never from an id or a name."""
        product_class = product.get("product_class")
        if product_class == m.CUSTODIAN_PRODUCT_CLASS:
            return _shape(
                "kit_custodian_bank",
                f"its class is {product_class}: it holds the claims of Pops and products and the cash behind them")
        if product_class in m.INSTRUMENT_PRODUCT_CLASSES and product.get("balance_container_ref"):
            return _shape(
                "kit_prepaid_issuer",
                f"an instrument class ({product_class}) with a balance_container_ref: it holds Pop balances")
        if product_class == _CHANNEL_CLASS:
            return _shape(
                "kit_channel",
                f"its class is {product_class}: Pops spend at it with an instrument it accepts")
        if product_class != _SINK_CLASS:
            return None
        binders = 0
        for _, other_vendor, _, other in self.products():
            if other.get("product_class") not in m.INSTRUMENT_PRODUCT_CLASSES:
                continue
            target = self.role_target(other_vendor, other, m.FUNDING_RAIL_ROLE)
            if target is not None and target[3] is product:
                binders += 1
        if binders:
            return _shape(
                "kit_funding_rail",
                f"{binders} instrument(s) bind it through the role {m.FUNDING_RAIL_ROLE}")
        found = self.profile_of(product)
        profile = found[1] if found else None
        if profile is not None:
            if any(demand.get("settlement_demand_id") == m.SD_LOAD_POP_TO_RAIL
                   for _, demand in d.iter_demands(profile)):
                return _shape(
                    "kit_funding_rail",
                    f"its profile declares the settlement demand {m.SD_LOAD_POP_TO_RAIL}")
            forwarding = [
                intent for _, intent in _dicts(profile.get("transaction_intents"))
                if _dicts(intent.get("destinations"))
            ]
            if forwarding:
                return _shape(
                    "kit_path_sink",
                    f"a {_SINK_CLASS} whose profile forwards {len(forwarding)} intent(s) to a next party")
        return None

    def agreed_shape(self, products: list[tuple[dict[str, Any], dict[str, Any]]],
                     of_what: str) -> Optional[dict[str, Any]]:
        """The one shape a group of products shares, when they all have it."""
        shapes = [self.product_shape(vendor, product) for vendor, product in products]
        if not shapes or any(s is None for s in shapes):
            return None
        kits = {s["kit"] for s in shapes if s is not None}
        if len(kits) != 1:
            return None
        first = shapes[0]
        assert first is not None
        return {"kit": first["kit"], "label": first["label"], "why": f"{of_what}: {first['why']}"}

    # ============================================================= vendors

    def vendor(self, node: dict[str, Any], vi: int, vendor: dict[str, Any]) -> dict[str, Any]:
        vendor_id = vendor.get("vendor_id")
        path = self.vendor_path(vi)
        ids = {"vendor_id": vendor_id}
        identity = [
            _id_field("vendor_id", vendor_id, f"{path}.vendor_id"),
            _field("vendor_label", vendor.get("vendor_label"), f"{path}.vendor_label",
                   edit=_edit("update_vendor", "vendor_label", **ids)),
            _field("operational", vendor.get("operational"), f"{path}.operational",
                   edit=_edit("update_vendor", "operational", **ids),
                   help="A vendor that is not operational accepts nothing"),
            _field("region_id", vendor.get("region_id"), f"{path}.region_id", type="ref",
                   options=self.region_ids(), edit=_edit("update_vendor", "region_id", **ids)),
        ]
        rows = []
        for pi, product in _dicts(vendor.get("products")):
            p_path = self.product_path(vi, vendor, pi)
            p_ids = {"product_id": product.get("product_id"), "vendor_id": vendor_id}
            rows.append(_row(
                str(product.get("product_label") or product.get("product_id")),
                an._product_node_id(vendor_id, product.get("product_id")) if product.get("product_id") else None,
                [
                    _id_field("product_id", product.get("product_id"), f"{p_path}.product_id"),
                    _field("product_label", product.get("product_label"), f"{p_path}.product_label",
                           edit=_edit("update_product", "product_label", **p_ids)),
                    _field("product_class", product.get("product_class"), f"{p_path}.product_class",
                           type="enum", options=list(_PRODUCT_CLASSES),
                           help="The class of a product is set when it is created"),
                    _field("pipeline_profile_id", product.get("pipeline_profile_id"),
                           f"{p_path}.pipeline_profile_id", type="ref", options=self.profile_ids(),
                           edit=_edit("bind_pipeline_profile", "pipeline_profile_id", **p_ids)),
                ],
                _actions(
                    _action("Rename product", "rename_product", "rename", **p_ids),
                    _action("Delete product", "delete_product", "delete", **p_ids),
                ),
            ))
        owned = [(vendor, product) for _, product in _dicts(vendor.get("products"))]
        return _payload(
            node["id"], "vendor", vendor_id, str(vendor.get("vendor_label") or vendor_id),
            [_section("Vendor", identity), _section("Products", [], rows)],
            _actions(
                _action("Add product", "create_product", "create", **ids),
                _action("Edit vendor", "update_vendor", "update", **ids),
                _action("Rename vendor", "rename_vendor", "rename", **ids),
                _action("Clone vendor", "clone_vendor", "clone", **ids),
                _action("Delete vendor", "delete_vendor", "delete", **ids),
            ),
            node.get("attrs"),
            self.agreed_shape(owned, "every product of this vendor has the shape"),
        )

    # ============================================================ products

    def link_fields(self, pop: dict[str, Any], pop_path: str, list_key: str, index: int,
                    link: dict[str, Any]) -> list[dict[str, Any]]:
        """Every field of one product link or channel link of a Pop."""
        path = _at(pop_path, list_key, pop.get(list_key), index)
        ids = {"pop_id": pop.get("pop_id"), "vendor_id": link.get("vendor_id"),
               "product_id": link.get("product_id")}
        op = "update_product_link" if list_key == "product_links" else "update_channel_link"
        keys = (
            ("known", "onboarded_count", "load_target_amount", "loads_per_month",
             "withdraws_per_month", "opening_balance", "daily_attrition")
            if list_key == "product_links" else ("known", "spend_share")
        )
        fields = [
            _field("vendor_id", link.get("vendor_id"), f"{path}.vendor_id", label="Vendor", type="ref",
                   help="The link is addressed by its target; delete it and create another to retarget"),
            _field("product_id", link.get("product_id"), f"{path}.product_id", label="Product", type="ref",
                   help="The link is addressed by its target; delete it and create another to retarget"),
        ]
        for key in keys:
            fields.append(_field(key, link.get(key), f"{path}.{key}", edit=_edit(op, key, **ids)))
        return fields

    def link_actions(self, pop: dict[str, Any], list_key: str, link: dict[str, Any]) -> list[dict[str, Any]]:
        ids = {"pop_id": pop.get("pop_id"), "vendor_id": link.get("vendor_id"),
               "product_id": link.get("product_id")}
        if list_key == "product_links":
            return _actions(
                _action("Edit product link", "update_product_link", "update", **ids),
                _action("Delete product link", "delete_product_link", "delete", **ids),
            )
        return _actions(
            _action("Edit channel link", "update_channel_link", "update", **ids),
            _action("Delete channel link", "delete_channel_link", "delete", **ids),
        )

    def holders_of(self, vendor_id: Any, product_id: Any) -> list[dict[str, Any]]:
        """The product links and channel links of every Pop that name a
        product, and the Pops that bank at it when it is their custodian."""
        rows = []
        for index, pop in self.pops():
            pop_path = self.pop_path(index)
            pop_name = pop.get("pop_label") or pop.get("pop_id")
            for list_key, what in (("product_links", "product link"), ("channel_links", "channel link")):
                for li, link in _dicts(pop.get(list_key)):
                    if link.get("product_id") != product_id or link.get("vendor_id") != vendor_id:
                        continue
                    rows.append(_row(
                        f"{pop_name}: {what}",
                        an._pop_node_id(pop.get("pop_id")) if pop.get("pop_id") else None,
                        self.link_fields(pop, pop_path, list_key, li, link),
                        self.link_actions(pop, list_key, link),
                    ))
            # A custodian is held through own funds, not through a link.
            own = pop.get("own_funds") if isinstance(pop.get("own_funds"), dict) else {}
            ref = own.get("custodian_product")
            if (isinstance(ref, dict) and ref.get("product_id") == product_id
                    and ref.get("vendor_id") in (None, vendor_id)):
                ids = {"pop_id": pop.get("pop_id")}
                rows.append(_row(
                    f"{pop_name}: bank claim",
                    an._pop_node_id(pop.get("pop_id")) if pop.get("pop_id") else None,
                    [
                        _field("cash_share", own.get("cash_share"), f"{pop_path}.own_funds.cash_share",
                               edit=_edit("set_own_funds", "cash_share", **ids)),
                        _field("claim_ref", own.get("claim_ref"), f"{pop_path}.own_funds.claim_ref",
                               edit=_edit("set_own_funds", "claim_ref", **ids)),
                    ],
                    _actions(_action("Unbind custodian", "unbind_pop_custodian", "update", **ids)),
                ))
        return rows

    def product(self, node: dict[str, Any], vi: int, vendor: dict[str, Any], pi: int,
                product: dict[str, Any]) -> dict[str, Any]:
        vendor_id, product_id = vendor.get("vendor_id"), product.get("product_id")
        product_class = product.get("product_class")
        path = self.product_path(vi, vendor, pi)
        ids = {"product_id": product_id, "vendor_id": vendor_id}
        found = self.profile_of(product)
        profile = found[1] if found else None
        containers = _dicts(profile.get("value_container_construction")) if profile else []

        def upd(key: str) -> Optional[dict[str, Any]]:
            return _edit("update_product", key, **ids)

        sections = [_section("Product", [
            _id_field("product_id", product_id, f"{path}.product_id"),
            _field("product_label", product.get("product_label"), f"{path}.product_label",
                   edit=upd("product_label")),
            _field("product_class", product_class, f"{path}.product_class", type="enum",
                   options=list(_PRODUCT_CLASSES),
                   help="The class of a product is set when it is created"),
            _field("vendor", vendor_id, f"{self.vendor_path(vi)}.vendor_id", type="ref",
                   help="The vendor that owns the product"),
        ])]

        # ---- pipeline: profile, default role, bound roles
        roles = d.entity_roles(product)
        role_rows = []
        for role, selector in roles.items():
            role_path = f"{path}.pipeline_role_bindings.entity_roles.{role}"
            role_rows.append(_row(
                str(role),
                self.binding_node(selector),
                [
                    _field("role", role, f"{role_path}#role", type="string",
                           help="The role name is the key of the binding; clear it and bind another to rename"),
                    _field("selector", selector, role_path, type="object",
                           edit=_edit("set_role_binding", "selector", role=role, **ids)),
                ],
                _actions(_action("Clear role binding", "clear_role_binding", "delete", role=role, **ids)),
            ))
        sections.append(_section("Pipeline", [
            _field("pipeline_profile_id", product.get("pipeline_profile_id"), f"{path}.pipeline_profile_id",
                   type="ref", options=self.profile_ids(),
                   edit=_edit("bind_pipeline_profile", "pipeline_profile_id", **ids)),
            _field("default_product_role", d.bindings(product).get("default_product_role"),
                   f"{path}.pipeline_role_bindings.default_product_role", type="ref",
                   options=[r for r in roles if isinstance(r, str)],
                   edit=_edit("set_default_product_role", "default_product_role", **ids)),
        ], role_rows))

        # ---- frictions
        if (product_class in m.INSTRUMENT_PRODUCT_CLASSES
                or product.get("onboarding_friction") is not None
                or product.get("transaction_friction") is not None):
            sections.append(_section("Frictions", [
                _field(key, product.get(key), f"{path}.{key}", type="object", edit=upd(key))
                for key in ("onboarding_friction", "transaction_friction")
            ]))

        # ---- channel
        channel_keys = ("accepted_instrument_classes", "message_pattern", "capture_delay_days",
                        "capture_rate", "served_needs", "coding_table")
        if product_class == _CHANNEL_CLASS or any(product.get(k) is not None for k in channel_keys):
            sections.append(_section("Channel", [
                _field(key, product.get(key), f"{path}.{key}", edit=upd(key))
                for key in ("accepted_instrument_classes", "message_pattern", "capture_delay_days", "capture_rate")
            ]))
            need_rows = [
                _row(
                    " / ".join(str(need.get(k)) for k in ("geography", "category", "presence")), None,
                    [_field(k, need.get(k), f"{_at(path, 'served_needs', product.get('served_needs'), ni)}.{k}",
                            type="enum" if k != "category" else "string",
                            options=(list(m.NEED_GEOGRAPHIES) if k == "geography"
                                     else list(m.NEED_PRESENCES) if k == "presence" else None),
                            help="Edited through the whole served needs list")
                     for k in ("geography", "category", "presence")],
                )
                for ni, need in _dicts(product.get("served_needs"))
            ]
            sections.append(_section("Served needs", [
                _field("served_needs", product.get("served_needs"), f"{path}.served_needs", type="list",
                       edit=upd("served_needs")),
            ], need_rows))
            table = product.get("coding_table") if isinstance(product.get("coding_table"), dict) else {}
            coding_rows = [
                _row(str(category), None, [
                    _field("category", category, f"{path}.coding_table.{category}#category", type="string",
                           help="'default' codes every category the table does not name"),
                    _field("mcc", entry.get("mcc"), f"{path}.coding_table.{category}.mcc", type="string",
                           help="Four digits; a carried field, not a fee driver"),
                    _field("threeds_rate", entry.get("threeds_rate"),
                           f"{path}.coding_table.{category}.threeds_rate", type="number",
                           help="In [0, 1]; a carried field, not a draw"),
                ])
                for category, entry in table.items() if isinstance(entry, dict)
            ]
            sections.append(_section("Coding table", [
                _field("coding_table", product.get("coding_table"), f"{path}.coding_table", type="object",
                       edit=upd("coding_table")),
            ], coding_rows))

        # ---- instrument: balance container and claims
        claim_keys = ("balance_container_ref", "claims", "settlement_claim_ref", "fee_claim_ref")
        if product_class in m.INSTRUMENT_PRODUCT_CLASSES or any(product.get(k) is not None for k in claim_keys):
            scoped = [
                c.get("container_ref") for _, c in containers
                if m.is_holder_scoped_pattern(str(c.get("path_pattern") or ""))
            ]
            fields = [
                _field("balance_container_ref", product.get("balance_container_ref"),
                       f"{path}.balance_container_ref", type="ref", options=scoped,
                       edit=upd("balance_container_ref")),
            ]
            for key, op, what in (
                ("settlement_claim_ref", "set_settlement_claim_ref", "Settlement claim"),
                ("fee_claim_ref", "set_fee_claim_ref", "Fee claim"),
            ):
                ref = product.get(key) if isinstance(product.get(key), dict) else {}
                for part, other in (("custodian_role", "claim_ref"), ("claim_ref", "custodian_role")):
                    # The operation takes both halves; the half not being
                    # edited rides along with its current value.
                    companion = {other: ref.get(other)}
                    fields.append(_field(
                        f"{key}.{part}", ref.get(part), f"{path}.{key}.{part}",
                        label=f"{what}: {_label(part).lower()}", type="string",
                        edit=_edit(op, part, **ids, **companion) if ref.get(other) is not None else None,
                    ))
            claim_rows = []
            for ci, claim in _dicts(product.get("claims")):
                c_path = _at(path, "claims", product.get("claims"), ci)
                target = self.role_target(vendor, product, claim.get("custodian_role"))
                opening = None
                opening_path = f"{c_path}#opening_amount"
                opening_edit = None
                if target is not None and target[3].get("product_class") == m.CUSTODIAN_PRODUCT_CLASS:
                    tvi, tvendor, tpi, custodian = target
                    c_ids = {"product_id": custodian.get("product_id"), "vendor_id": tvendor.get("vendor_id"),
                             "holder_id": product_id, "claim_ref": claim.get("claim_ref")}
                    opening_edit = _edit("set_deposit_opening", "opening_amount", **c_ids)
                    opening_path = (f"{self.product_path(tvi, tvendor, tpi)}.deposit_opening_balances"
                                    f"[{product_id}/{claim.get('claim_ref')}].opening_amount")
                    for ri, row in _dicts(custodian.get("deposit_opening_balances")):
                        if row.get("holder_id") == product_id and row.get("claim_ref") == claim.get("claim_ref"):
                            opening = row.get("opening_amount")
                            opening_path = (_at(self.product_path(tvi, tvendor, tpi), "deposit_opening_balances",
                                                custodian.get("deposit_opening_balances"), ri) + ".opening_amount")
                            break
                claim_rows.append(_row(
                    str(claim.get("claim_ref")),
                    (an._product_node_id(target[1].get("vendor_id"), target[3].get("product_id"))
                     if target is not None else None),
                    [
                        _field("claim_ref", claim.get("claim_ref"), f"{c_path}.claim_ref", type="string",
                               help="A claim is declared whole; clear it and set another to change it"),
                        _field("custodian_role", claim.get("custodian_role"), f"{c_path}.custodian_role",
                               type="ref", options=[r for r in roles if isinstance(r, str)],
                               help="A role this product binds to a CustodianProduct"),
                        _field("opening_amount", opening, opening_path,
                               label="Opening amount at the custodian", type="number", edit=opening_edit,
                               help="Authored on the custodian as a deposit_opening_balances row"),
                    ],
                    _actions(_action(
                        "Clear claim", "clear_product_claim", "delete",
                        claim_ref=claim.get("claim_ref"), custodian_role=claim.get("custodian_role"), **ids)),
                ))
            sections.append(_section("Balances and claims", fields, claim_rows))

        # ---- custodian: deposit openings
        if product_class == m.CUSTODIAN_PRODUCT_CLASS or product.get("deposit_opening_balances") is not None:
            deposit_rows = []
            for ri, row in _dicts(product.get("deposit_opening_balances")):
                r_path = _at(path, "deposit_opening_balances", product.get("deposit_opening_balances"), ri)
                r_ids = {**ids, "holder_id": row.get("holder_id"), "claim_ref": row.get("claim_ref")}
                holder_node = None
                if d.find_pop(self.doc, row.get("holder_id")) is not None:
                    holder_node = an._pop_node_id(row.get("holder_id"))
                else:
                    held_by = self.find_product(None, row.get("holder_id"))
                    if held_by is not None:
                        holder_node = an._product_node_id(held_by[1].get("vendor_id"), row.get("holder_id"))
                deposit_rows.append(_row(
                    f"{row.get('holder_id')} / {row.get('claim_ref')}", holder_node,
                    [
                        _field("holder_id", row.get("holder_id"), f"{r_path}.holder_id", type="ref",
                               help="The product_id or pop_id that holds the claim"),
                        _field("claim_ref", row.get("claim_ref"), f"{r_path}.claim_ref", type="string",
                               help="The holder's reference for its claim"),
                        _field("opening_amount", row.get("opening_amount"), f"{r_path}.opening_amount",
                               edit=_edit("set_deposit_opening", "opening_amount", **r_ids)),
                        _field("currency", row.get("currency"), f"{r_path}.currency",
                               edit=(_edit("set_deposit_opening", "currency", **r_ids,
                                           opening_amount=row.get("opening_amount"))
                                     if _number(row.get("opening_amount")) is not None else None)),
                    ],
                    _actions(_action("Clear deposit opening", "clear_deposit_opening", "delete", **r_ids)),
                ))
            sections.append(_section("Deposit openings", [], deposit_rows))

        # ---- container openings
        openings = d.container_openings(product)
        opening_rows = []
        seen: set[Any] = set()
        for oi, row in _dicts(openings):
            ref = row.get("container_ref")
            seen.add(ref)
            o_path = _at(f"{path}.pipeline_role_bindings", "value_container_balances", openings, oi)
            o_ids = {**ids, "container_ref": ref}
            opening_rows.append(_row(str(ref), self.container_node(found, ref), [
                _field("container_ref", ref, f"{o_path}.container_ref", type="ref",
                       options=[c.get("container_ref") for _, c in containers],
                       help="A container of the bound profile that is not context-scoped"),
                _field("opening_amount", row.get("opening_amount"), f"{o_path}.opening_amount",
                       edit=_edit("set_container_opening", "opening_amount", **o_ids)),
                _field("currency", row.get("currency"), f"{o_path}.currency",
                       edit=(_edit("set_container_opening", "currency", **o_ids,
                                   opening_amount=row.get("opening_amount"))
                             if _number(row.get("opening_amount")) is not None else None)),
            ], _actions(_action("Clear container opening", "clear_container_opening", "delete", **o_ids))))
        for _, container in containers:
            ref = container.get("container_ref")
            if ref in seen or ref is None or m.is_holder_scoped_pattern(str(container.get("path_pattern") or "")):
                continue
            o_ids = {**ids, "container_ref": ref}
            opening_rows.append(_row(f"{ref} (opens at zero)", self.container_node(found, ref), [
                _field("container_ref", ref,
                       f"{path}.pipeline_role_bindings.value_container_balances[{ref}].container_ref",
                       type="ref", help="A container of the bound profile with no opening row"),
                _field("opening_amount", None,
                       f"{path}.pipeline_role_bindings.value_container_balances[{ref}].opening_amount",
                       type="number", edit=_edit("set_container_opening", "opening_amount", **o_ids)),
            ]))
        sections.append(_section("Container openings", [], opening_rows))

        sections.append(_section("Held by Pops", [], self.holders_of(vendor_id, product_id)))

        actions = _actions(
            _action("Edit product", "update_product", "update", **ids),
            _action("Rename product", "rename_product", "rename", **ids),
            _action("Clone product", "clone_product", "clone", **ids),
            _action("Delete product", "delete_product", "delete", **ids),
            _action("Bind pipeline profile", "bind_pipeline_profile", "update", **ids),
            _action("Set role binding", "set_role_binding", "update", **ids),
            _action("Set container opening", "set_container_opening", "update", **ids),
            _action("Set claim", "set_product_claim", "create", **ids),
        )
        if product_class == m.CUSTODIAN_PRODUCT_CLASS:
            actions += _actions(_action("Set deposit opening", "set_deposit_opening", "update", **ids))
        return _payload(
            node["id"], "product", product_id, str(product.get("product_label") or product_id),
            sections, actions, node.get("attrs"), self.product_shape(vendor, product),
        )

    def container_node(self, found: Optional[tuple[int, dict[str, Any]]], ref: Any) -> Optional[str]:
        if found is None or ref is None:
            return None
        profile = found[1]
        if any(c.get("container_ref") == ref for _, c in _dicts(profile.get("value_container_construction"))):
            return an._pv_container(profile.get("pipeline_profile_id"), ref)
        return None

    # ================================================================ pops

    def pop(self, node: dict[str, Any], index: int, pop: dict[str, Any]) -> dict[str, Any]:
        pop_id = pop.get("pop_id")
        path = self.pop_path(index)
        ids = {"pop_id": pop_id}

        def upd(key: str) -> Optional[dict[str, Any]]:
            return _edit("update_pop", key, **ids)

        identity = [
            _id_field("pop_id", pop_id, f"{path}.pop_id"),
            _field("pop_label", pop.get("pop_label"), f"{path}.pop_label", edit=upd("pop_label")),
            _field("pop_count", pop.get("pop_count"), f"{path}.pop_count", edit=upd("pop_count")),
            _field("daily_onboard", pop.get("daily_onboard"), f"{path}.daily_onboard", edit=upd("daily_onboard")),
            _field("daily_active", pop.get("daily_active"), f"{path}.daily_active", edit=upd("daily_active")),
            _field("daily_transact_amount", pop.get("daily_transact_amount"), f"{path}.daily_transact_amount",
                   edit=upd("daily_transact_amount")),
            _field("refund_to_purchase_ratio", pop.get("refund_to_purchase_ratio"),
                   f"{path}.refund_to_purchase_ratio", edit=upd("refund_to_purchase_ratio")),
            _field("region_id", pop.get("region_id"), f"{path}.region_id", type="ref",
                   options=self.region_ids(), edit=upd("region_id")),
        ]

        own = pop.get("own_funds") if isinstance(pop.get("own_funds"), dict) else {}
        own_path = f"{path}.own_funds"
        custodian_ref = own.get("custodian_product") if isinstance(own.get("custodian_product"), dict) else None

        def own_edit(key: str) -> Optional[dict[str, Any]]:
            return _edit("set_own_funds", key, **ids)

        own_fields = [
            _field("opening_amount", own.get("opening_amount"), f"{own_path}.opening_amount",
                   label="Opening amount per person", edit=own_edit("opening_amount")),
            _field("daily_income", own.get("daily_income"), f"{own_path}.daily_income",
                   edit=own_edit("daily_income")),
            _field("custodian_product", own.get("custodian_product"), f"{own_path}.custodian_product",
                   type="ref", options=self.custodian_refs(), edit=own_edit("custodian_product")),
            _field("cash_share", own.get("cash_share"), f"{own_path}.cash_share", edit=own_edit("cash_share")),
            _field("claim_ref", own.get("claim_ref"), f"{own_path}.claim_ref", edit=own_edit("claim_ref")),
        ]
        count = _number(pop.get("pop_count"))
        share = _number(own.get("cash_share"))
        effective_share = share if custodian_ref is not None and share is not None else 1.0
        opening = _amount(own.get("opening_amount"))
        scale = self.amount_scale_dp()
        cash = round(effective_share * opening * count, scale) if count is not None else None
        claim = round((1.0 - effective_share) * opening * count, scale) if count is not None else None
        own_fields += [
            _derived("opening_cash", "Opening cash", cash, own_path, type="money",
                     help="cash_share x opening_amount x pop_count: what the Pop holds as cash-in-hand at "
                          "world start (cash_share is 1 when no custodian is bound)"),
            _derived("opening_bank_claim", "Opening bank claim", claim, own_path, type="money",
                     help="(1 - cash_share) x opening_amount x pop_count: the claim the Pop opens with at "
                          "its custodian; the custodian authors it as a deposit opening row"),
        ]
        if custodian_ref is not None:
            claim_ref = own.get("claim_ref", m.DEFAULT_POP_CLAIM_REF)
            hit = self.find_product(custodian_ref.get("vendor_id"), custodian_ref.get("product_id"))
            authored, row_path, row_edit = None, f"{own_path}#custodian_opening_row", None
            if hit is not None:
                cvi, cvendor, cpi, custodian = hit
                c_path = self.product_path(cvi, cvendor, cpi)
                row_path = f"{c_path}.deposit_opening_balances[{pop_id}/{claim_ref}].opening_amount"
                row_edit = _edit("set_deposit_opening", "opening_amount",
                                 product_id=custodian.get("product_id"), vendor_id=cvendor.get("vendor_id"),
                                 holder_id=pop_id, claim_ref=claim_ref)
                for ri, row in _dicts(custodian.get("deposit_opening_balances")):
                    if row.get("holder_id") == pop_id and row.get("claim_ref") == claim_ref:
                        authored = row.get("opening_amount")
                        row_path = (_at(c_path, "deposit_opening_balances",
                                        custodian.get("deposit_opening_balances"), ri) + ".opening_amount")
                        break
            own_fields.append(_field(
                "custodian_opening_row", authored, row_path, label="Custodian opening row (authored)",
                type="number", edit=row_edit,
                help="The deposit_opening_balances row the custodian authors for this Pop; it must equal "
                     "the derived opening bank claim"))

        need_rows = []
        for ni, need in _dicts(pop.get("spending_needs")):
            n_path = _at(path, "spending_needs", pop.get("spending_needs"), ni)
            n_ids = {**ids, "geography": need.get("geography"), "category": need.get("category"),
                     "presence": need.get("presence")}
            need_rows.append(_row(
                " / ".join(str(need.get(k)) for k in ("geography", "category", "presence")), None,
                [
                    _field("geography", need.get("geography"), f"{n_path}.geography",
                           edit=_edit("update_spending_need", "new_geography", **n_ids)),
                    _field("category", need.get("category"), f"{n_path}.category",
                           edit=_edit("update_spending_need", "new_category", **n_ids)),
                    _field("presence", need.get("presence"), f"{n_path}.presence",
                           edit=_edit("update_spending_need", "new_presence", **n_ids)),
                    _field("share", need.get("share"), f"{n_path}.share",
                           edit=_edit("update_spending_need", "share", **n_ids)),
                    _field("avg_ticket", need.get("avg_ticket"), f"{n_path}.avg_ticket",
                           edit=_edit("update_spending_need", "avg_ticket", **n_ids)),
                ],
                _actions(_action("Delete spending need", "delete_spending_need", "delete", **n_ids)),
            ))

        link_sections = []
        for list_key, title in (("product_links", "Product links"), ("channel_links", "Channel links")):
            rows = []
            for li, link in _dicts(pop.get(list_key)):
                hit = self.find_product(link.get("vendor_id"), link.get("product_id"))
                target_name = (hit[3].get("product_label") if hit else None) or link.get("product_id")
                rows.append(_row(
                    str(target_name),
                    (an._product_node_id(link.get("vendor_id"), link.get("product_id"))
                     if link.get("vendor_id") and link.get("product_id") else None),
                    self.link_fields(pop, path, list_key, li, link),
                    self.link_actions(pop, list_key, link),
                ))
            link_sections.append(_section(title, [], rows))

        actions = _actions(
            _action("Edit Pop", "update_pop", "update", **ids),
            _action("Rename Pop", "rename_pop", "rename", **ids),
            _action("Clone Pop", "clone_pop", "clone", **ids),
            _action("Delete Pop", "delete_pop", "delete", **ids),
            _action("Set own funds", "set_own_funds", "update", **ids),
            _action("Bind custodian", "bind_pop_custodian", "update", **ids),
            (_action("Unbind custodian", "unbind_pop_custodian", "update", **ids)
             if custodian_ref is not None else None),
            _action("Add spending need", "create_spending_need", "create", **ids),
            _action("Add product link", "create_product_link", "create", **ids),
            _action("Add channel link", "create_channel_link", "create", **ids),
            _kit_action("kit_bank_pop", **ids),
            _kit_action("kit_attach_instrument", **ids),
            _kit_action("kit_attach_channel", **ids),
        )
        shape = None
        if custodian_ref is not None:
            shape = _shape("kit_bank_pop",
                           "its own_funds bind a custodian: it holds a claim there beside its cash")
        return _payload(
            node["id"], "pop", pop_id, str(pop.get("pop_label") or pop_id),
            [
                _section("Pop", identity),
                _section("Own funds", own_fields),
                _section("Spending needs", [], need_rows),
                *link_sections,
            ],
            actions, node.get("attrs"), shape,
        )

    # ================================================== regions, calendars

    def region(self, node: dict[str, Any], index: int, region: dict[str, Any]) -> dict[str, Any]:
        region_id = region.get("region_id")
        path = _at("", "regions", self.doc.get("regions"), index)
        ids = {"region_id": region_id}
        fields = [
            _id_field("region_id", region_id, f"{path}.region_id", label="Region id",
                      help="A region id is fixed once created"),
            _field("label", region.get("label"), f"{path}.label", edit=_edit("update_region", "label", **ids)),
            _field("calendar_id", region.get("calendar_id"), f"{path}.calendar_id", type="ref",
                   options=self.calendar_ids(), edit=_edit("update_region", "calendar_id", **ids)),
        ]
        rows = []
        for vi, vendor in self.vendors():
            if vendor.get("region_id") == region_id:
                v_ids = {"vendor_id": vendor.get("vendor_id")}
                rows.append(_row(
                    f"Vendor {vendor.get('vendor_label') or vendor.get('vendor_id')}",
                    an._vendor_node_id(vendor.get("vendor_id")),
                    [_field("region_id", vendor.get("region_id"), f"{self.vendor_path(vi)}.region_id",
                            type="ref", options=self.region_ids(),
                            edit=_edit("update_vendor", "region_id", **v_ids))]))
        for pi, pop in self.pops():
            if pop.get("region_id") == region_id:
                p_ids = {"pop_id": pop.get("pop_id")}
                rows.append(_row(
                    f"Pop {pop.get('pop_label') or pop.get('pop_id')}", an._pop_node_id(pop.get("pop_id")),
                    [_field("region_id", pop.get("region_id"), f"{self.pop_path(pi)}.region_id",
                            type="ref", options=self.region_ids(),
                            edit=_edit("update_pop", "region_id", **p_ids))]))
        return _payload(
            node["id"], "region", region_id, str(region.get("label") or region_id),
            [_section("Region", fields), _section("Vendors and Pops in this region", [], rows)],
            _actions(
                _action("Edit region", "update_region", "update", **ids),
                _action("Delete region", "delete_region", "delete", **ids),
            ),
            node.get("attrs"),
        )

    def calendar(self, node: dict[str, Any], index: int, calendar: dict[str, Any]) -> dict[str, Any]:
        calendar_id = calendar.get("calendar_id")
        path = _at("", "calendars", self.doc.get("calendars"), index)
        ids = {"calendar_id": calendar_id}
        fields = [_id_field("calendar_id", calendar_id, f"{path}.calendar_id", label="Calendar id",
                            help="A calendar id is fixed once created")]
        for key in ("weekend_profile", "holiday_source_policy", "non_working_overrides", "holiday_sources"):
            fields.append(_field(key, calendar.get(key), f"{path}.{key}",
                                 edit=_edit("update_calendar", key, **ids)))
        rows = []
        for ri, region in self.regions():
            if region.get("calendar_id") == calendar_id:
                r_path = _at("", "regions", self.doc.get("regions"), ri)
                rows.append(_row(
                    str(region.get("label") or region.get("region_id")),
                    an._region_node_id(region.get("region_id")) if region.get("region_id") else None,
                    [_field("calendar_id", region.get("calendar_id"), f"{r_path}.calendar_id", type="ref",
                            options=self.calendar_ids(),
                            edit=_edit("update_region", "calendar_id", region_id=region.get("region_id")))]))
        return _payload(
            node["id"], "calendar", calendar_id, str(calendar_id),
            [_section("Calendar", fields), _section("Regions that use this calendar", [], rows)],
            _actions(
                _action("Edit calendar", "update_calendar", "update", **ids),
                _action("Delete calendar", "delete_calendar", "delete", **ids),
            ),
            node.get("attrs"),
        )

    # ======================================================= profile rules
    #
    # One builder per rule kind returns the labeled fields of one rule. The
    # node of that rule and the profile's row for it use the same fields.

    def intent_fields(self, pid: Any, base: str, ii: int, intent: dict[str, Any],
                      rows: Any) -> list[dict[str, Any]]:
        path = _at(base, "transaction_intents", rows, ii)
        ids = {"pipeline_profile_id": pid, "intent_id": intent.get("intent_id")}
        fields = [
            _id_field("intent_id", intent.get("intent_id"), f"{path}.intent_id",
                      help="Incoming intents match this id exactly; it is not changed in place"),
            _field("destinations", intent.get("destinations"), f"{path}.destinations", type="list",
                   edit=_edit("update_intent", "destinations", **ids)),
        ]
        if intent.get("source_volume_ratio") is not None:
            fields.append(_field("source_volume_ratio", intent.get("source_volume_ratio"),
                                 f"{path}.source_volume_ratio", type="number"))
        return fields

    def destination_fields(self, pid: Any, intent_path: str, intent: dict[str, Any], di: int,
                           dest: dict[str, Any]) -> list[dict[str, Any]]:
        path = _at(intent_path, "destinations", intent.get("destinations"), di)
        ids = {"pipeline_profile_id": pid, "intent_id": intent.get("intent_id"), "index": di}
        op = "update_destination"
        fields = [
            _field("destination_role", dest.get("destination_role"), f"{path}.destination_role",
                   edit=_edit(op, "new_destination_role", **ids)),
            _field("outgoing_intent_id", dest.get("outgoing_intent_id"), f"{path}.outgoing_intent_id",
                   edit=_edit(op, "new_outgoing_intent_id", **ids)),
        ]
        for key in ("value_date_policy", "value_date_offset_days", "amount_basis", "currency_mode",
                    "routing_completion_mode"):
            fields.append(_field(key, dest.get(key), f"{path}.{key}", edit=_edit(op, key, **ids)))
        return fields

    def ledger_fields(self, pid: Any, base: str, li: int, ledger: dict[str, Any], rows: Any) -> list[dict[str, Any]]:
        path = _at(base, "ledger_construction", rows, li)
        ids = {"pipeline_profile_id": pid, "ledger_ref": ledger.get("ledger_ref")}
        pattern = str(ledger.get("path_pattern") or "")
        return [
            _id_field("ledger_ref", ledger.get("ledger_ref"), f"{path}.ledger_ref"),
            _field("path_pattern", ledger.get("path_pattern"), f"{path}.path_pattern",
                   edit=_edit("update_ledger", "path_pattern", **ids)),
            _field("normal_side", ledger.get("normal_side"), f"{path}.normal_side",
                   edit=_edit("update_ledger", "normal_side", **ids)),
            _derived("per_holder", "One row per holder", m.is_holder_scoped_pattern(pattern), path,
                     type="boolean",
                     help="True when the path has {ctx.holder}: the ledger keeps one row per holder"),
        ]

    def container_fields(self, pid: Any, base: str, ci: int, container: dict[str, Any],
                         rows: Any) -> list[dict[str, Any]]:
        path = _at(base, "value_container_construction", rows, ci)
        ids = {"pipeline_profile_id": pid, "container_ref": container.get("container_ref")}
        pattern = str(container.get("path_pattern") or "")
        return [
            _id_field("container_ref", container.get("container_ref"), f"{path}.container_ref"),
            _field("path_pattern", container.get("path_pattern"), f"{path}.path_pattern",
                   edit=_edit("update_container", "path_pattern", **ids)),
            _derived("context_scoped", "Context-scoped", m.is_holder_scoped_pattern(pattern), path,
                     type="boolean",
                     help="True when the path has {ctx.holder}: the container holds one row per holder, "
                          "takes no opening row and is never a payment source"),
        ]

    def posting_fields(self, pid: Any, base: str, index: int, rule: dict[str, Any], rows: Any,
                       profile: dict[str, Any]) -> list[dict[str, Any]]:
        path = _at(base, "posting_rules", rows, index)
        ids = {"pipeline_profile_id": pid, "index": index}
        op = "update_posting_rule"
        ledgers = [l.get("ledger_ref") for _, l in _dicts(profile.get("ledger_construction"))]
        fields = [
            _field("trigger_id", rule.get("trigger_id"), f"{path}.trigger_id",
                   edit=_edit(op, "new_trigger_id", **ids)),
            _field("source_ledger_ref", rule.get("source_ledger_ref"), f"{path}.source_ledger_ref",
                   type="ref", options=ledgers, edit=_edit(op, "source_ledger_ref", **ids)),
            _field("destination_ledger_ref", rule.get("destination_ledger_ref"),
                   f"{path}.destination_ledger_ref", type="ref", options=ledgers,
                   edit=_edit(op, "destination_ledger_ref", **ids)),
        ]
        for key in ("amount_basis", "value_date_policy", "value_date_offset_days"):
            fields.append(_field(key, rule.get(key), f"{path}.{key}", edit=_edit(op, key, **ids)))
        return fields

    def transfer_fields(self, pid: Any, base: str, index: int, rule: dict[str, Any], rows: Any,
                        profile: dict[str, Any]) -> list[dict[str, Any]]:
        path = _at(base, "asset_transfer_rules", rows, index)
        ids = {"pipeline_profile_id": pid, "index": index}
        op = "update_asset_transfer"
        containers = [c.get("container_ref") for _, c in _dicts(profile.get("value_container_construction"))]
        fields = [_field("trigger_id", rule.get("trigger_id"), f"{path}.trigger_id",
                         edit=_edit(op, "new_trigger_id", **ids))]
        for side in ("source", "destination"):
            fields.append(_field(f"{side}_container_ref", rule.get(f"{side}_container_ref"),
                                 f"{path}.{side}_container_ref", type="ref", options=containers,
                                 edit=_edit(op, f"{side}_container_ref", **ids)))
            fields.append(_field(f"{side}_claim", rule.get(f"{side}_claim"), f"{path}.{side}_claim",
                                 type="object", edit=_edit(op, f"{side}_claim", **ids)))
        for key in ("amount_basis", "value_date_policy", "value_date_offset_days"):
            fields.append(_field(key, rule.get(key), f"{path}.{key}", edit=_edit(op, key, **ids)))
        return fields

    def step_rows(self, pid: Any, contract_path: str, contract: dict[str, Any],
                  target: dict[str, Any]) -> list[dict[str, Any]]:
        """The non-payment steps of one fee or one demand, as rows."""
        rows = []
        steps = contract.get("non_payment_sequence")
        for si, step in _dicts(steps):
            path = _at(contract_path, "non_payment_sequence", steps, si)
            ids = {"pipeline_profile_id": pid, **target, "index": si}
            keys = ["event_type", "date_policy", "date_offset_days", "overdue_amount", "text"]
            penalty_keys = ("penalty_fee_id", "amount_percentage", "fixed_amount", "continue_while_unpaid",
                            "recurrence_date_policy", "recurrence_date_offset_days", "recurrence_anchor")
            keys += [k for k in penalty_keys if step.get("event_type") == "penalty" or step.get(k) is not None]
            fields = []
            for key in keys:
                fields.append(_field(
                    key, step.get(key), f"{path}.{key}", label=_STEP_LABELS.get(key),
                    type="money" if key == "fixed_amount" else None,
                    edit=_edit("update_non_payment_step", key, **ids)))
            rows.append(_row(
                f"{si + 1}. {step.get('event_type')}", None, fields,
                _actions(_action("Delete step", "delete_non_payment_step", "delete", **ids)),
            ))
        return rows

    def fee_sections(self, pid: Any, base: str, seqs: Any, si: int, seq: dict[str, Any], fi: int,
                     fee: dict[str, Any]) -> list[dict[str, Any]]:
        seq_path = _at(base, "fee_sequences", seqs, si)
        path = _at(seq_path, "fees", seq.get("fees"), fi)
        ids = {"pipeline_profile_id": pid, "fee_id": fee.get("fee_id")}
        identity = [
            _id_field("fee_id", fee.get("fee_id"), f"{path}.fee_id"),
            _field("sequence_id", seq.get("sequence_id"), f"{seq_path}.sequence_id", type="string",
                   help="The fee sequence that holds the fee; a fee may be triggered by an earlier fee "
                        "of the same sequence"),
            _field("trigger_ids", fee.get("trigger_ids"), f"{path}.trigger_ids", type="list",
                   edit=_edit("update_fee", "trigger_ids", **ids)),
        ]
        parties = [
            _field(key, fee.get(key), f"{path}.{key}", edit=_edit("set_fee_parties", key, **ids))
            for key in ("beneficiary_role", "payer_role", "beneficiary_product_role")
        ]
        price = [
            _field(key, fee.get(key), f"{path}.{key}", type="money" if key == "count_cost" else None,
                   edit=_edit("set_fee_price", key, **ids))
            for key in ("count_cost", "amount_percentage", "formula_ref")
        ]
        terms = [
            _field(key, fee.get(key), f"{path}.{key}", edit=_edit("set_payment_terms", key, **ids))
            for key in ("invoice_issue_date_policy", "invoice_issue_date_offset_days",
                        "payment_due_date_policy", "payment_due_date_offset_days",
                        "settlement_value_date_policy", "settlement_value_date_offset_days",
                        "settlement_trigger_event")
        ]
        other = [
            _field(key, fee.get(key), f"{path}.{key}", edit=_edit("update_fee", key, **ids))
            for key in ("non_payable_statement", "allow_settlement_netting", "filter")
        ]
        return [
            _section("Fee", identity),
            _section("Parties", parties),
            _section("Price", price),
            _section("Payment terms", terms),
            _section("Other", other),
            _section("Non-payment steps", [], self.step_rows(pid, path, fee, {"fee_id": fee.get("fee_id")})),
        ]

    def demand_sections(self, pid: Any, base: str, seqs: Any, si: int, seq: dict[str, Any], di: int,
                        demand: dict[str, Any]) -> list[dict[str, Any]]:
        seq_path = _at(base, "settlement_demand_sequences", seqs, si)
        path = _at(seq_path, "settlement_demands", seq.get("settlement_demands"), di)
        demand_id = demand.get("settlement_demand_id")
        ids = {"pipeline_profile_id": pid, "settlement_demand_id": demand_id}
        identity = [
            _id_field("settlement_demand_id", demand_id, f"{path}.settlement_demand_id"),
            _field("sequence_id", seq.get("sequence_id"), f"{seq_path}.sequence_id", type="string",
                   help="The settlement demand sequence that holds the demand"),
            _field("trigger_ids", demand.get("trigger_ids"), f"{path}.trigger_ids", type="list",
                   edit=_edit("update_settlement_demand", "trigger_ids", **ids)),
        ]
        parties = [
            _field(key, demand.get(key), f"{path}.{key}", edit=_edit("set_demand_parties", key, **ids))
            for key in ("creditor_role", "debtor_role")
        ]
        price = [
            _field(key, demand.get(key), f"{path}.{key}", type="money" if key == "count_cost" else None,
                   edit=_edit("set_demand_price", key, **ids))
            for key in ("amount_percentage", "count_cost", "formula_ref")
        ]
        netting = [_field("netting", demand.get("netting"), f"{path}.netting",
                          edit=_edit("set_demand_netting", "netting", **ids))]
        terms = [
            _field(key, demand.get(key), f"{path}.{key}", edit=_edit("set_payment_terms", key, **ids))
            for key in ("invoice_issue_date_policy", "invoice_issue_date_offset_days",
                        "payment_due_date_policy", "payment_due_date_offset_days")
        ]
        return [
            _section("Settlement demand", identity),
            _section("Parties", parties),
            _section("Price", price),
            _section("Netting", netting),
            _section("Payment terms", terms),
            _section("Non-payment steps", [],
                     self.step_rows(pid, path, demand, {"settlement_demand_id": demand_id})),
        ]

    def policy_fields(self, pid: Any, base: str, index: int, policy: dict[str, Any], rows: Any,
                      profile: dict[str, Any]) -> list[dict[str, Any]]:
        path = _at(base, "settlement_payment_policies", rows, index)
        ids = {"pipeline_profile_id": pid, "applies_to_category": policy.get("applies_to_category")}
        op = "update_payment_policy"
        containers = [
            c.get("container_ref") for _, c in _dicts(profile.get("value_container_construction"))
            if not m.is_holder_scoped_pattern(str(c.get("path_pattern") or ""))
        ]
        fields = [
            _field("applies_to_category", policy.get("applies_to_category"), f"{path}.applies_to_category",
                   type="string", help="The invoice category the policy pays; one policy per category"),
            _field("source_container_ref", policy.get("source_container_ref"), f"{path}.source_container_ref",
                   type="ref", options=containers, edit=_edit(op, "source_container_ref", **ids)),
            _field("source_claim", policy.get("source_claim"), f"{path}.source_claim", type="object",
                   edit=_edit(op, "source_claim", **ids)),
        ]
        for key in ("auto_pay_enabled", "hold_default", "grace_ticks", "non_payable_statement"):
            fields.append(_field(key, policy.get(key), f"{path}.{key}", edit=_edit(op, key, **ids)))
        return fields

    def map_fields(self, pid: Any, base: str, index: int, row: dict[str, Any], rows: Any,
                   profile: dict[str, Any]) -> list[dict[str, Any]]:
        path = _at(base, "ledger_value_container_map", rows, index)
        ids = {"pipeline_profile_id": pid, "ledger_ref": row.get("ledger_ref")}
        op = "update_ledger_map"
        containers = [c.get("container_ref") for _, c in _dicts(profile.get("value_container_construction"))]
        fields = [
            _field("ledger_ref", row.get("ledger_ref"), f"{path}.ledger_ref", type="ref",
                   options=[l.get("ledger_ref") for _, l in _dicts(profile.get("ledger_construction"))],
                   help="The ledger this map reconciles; one map per ledger"),
            _field("container_ref", row.get("container_ref"), f"{path}.container_ref", type="ref",
                   options=containers, edit=_edit(op, "container_ref", **ids)),
        ]
        # A claim target is both halves; the half not being edited rides along.
        for part, other in (("custodian_role", "claim_ref"), ("claim_ref", "custodian_role")):
            fields.append(_field(
                part, row.get(part), f"{path}.{part}",
                edit=(_edit(op, part, **ids, **{other: row.get(other)})
                      if row.get(other) is not None else None)))
        fields.append(_field("mapping_mode", row.get("mapping_mode"), f"{path}.mapping_mode",
                             edit=_edit(op, "mapping_mode", **ids)))
        return fields

    def trigger_rows(self, pid: Any, base: str, profile: dict[str, Any], trigger: Any) -> list[dict[str, Any]]:
        """The rules of a profile that one id triggers, as rows that jump."""
        rows = []
        seqs = profile.get("fee_sequences")
        for si, seq in _dicts(seqs):
            for fi, fee in _dicts(seq.get("fees")):
                if trigger in (fee.get("trigger_ids") or []) and fee.get("fee_id"):
                    path = _at(_at(base, "fee_sequences", seqs, si), "fees", seq.get("fees"), fi)
                    rows.append(_row(f"Fee {fee.get('fee_id')}", an._pv_fee(pid, fee.get("fee_id")), [
                        _field("trigger_ids", fee.get("trigger_ids"), f"{path}.trigger_ids", type="list",
                               edit=_edit("update_fee", "trigger_ids", pipeline_profile_id=pid,
                                          fee_id=fee.get("fee_id")))]))
        seqs = profile.get("settlement_demand_sequences")
        for si, seq in _dicts(seqs):
            for di, demand in _dicts(seq.get("settlement_demands")):
                demand_id = demand.get("settlement_demand_id")
                if trigger in (demand.get("trigger_ids") or []) and demand_id:
                    path = _at(_at(base, "settlement_demand_sequences", seqs, si), "settlement_demands",
                               seq.get("settlement_demands"), di)
                    rows.append(_row(f"Settlement demand {demand_id}", an._pv_demand(pid, demand_id), [
                        _field("trigger_ids", demand.get("trigger_ids"), f"{path}.trigger_ids", type="list",
                               edit=_edit("update_settlement_demand", "trigger_ids", pipeline_profile_id=pid,
                                          settlement_demand_id=demand_id))]))
        rules = profile.get("posting_rules")
        for index, rule in _dicts(rules):
            if rule.get("trigger_id") == trigger:
                rows.append(_row(f"Posting rule {index + 1}", an._pv_posting(pid, index),
                                 self.posting_fields(pid, base, index, rule, rules, profile)))
        rules = profile.get("asset_transfer_rules")
        for index, rule in _dicts(rules):
            if rule.get("trigger_id") == trigger:
                rows.append(_row(f"Asset transfer {index + 1}", an._pv_transfer(pid, index),
                                 self.transfer_fields(pid, base, index, rule, rules, profile)))
        return rows

    # ============================================================= profile

    def profile(self, node: dict[str, Any], index: int, profile: dict[str, Any]) -> dict[str, Any]:
        pid = profile.get("pipeline_profile_id")
        base = self.profile_path(index)
        ids = {"pipeline_profile_id": pid}
        bound = self.products_bound_to(pid)
        product_rows = [
            _row(
                str(product.get("product_label") or product.get("product_id")),
                an._product_node_id(vendor.get("vendor_id"), product.get("product_id")),
                [
                    _field("product_id", product.get("product_id"),
                           f"{self.product_path(vi, vendor, pi)}.product_id", label="Product", type="ref"),
                    _field("vendor_id", vendor.get("vendor_id"), f"{self.vendor_path(vi)}.vendor_id",
                           label="Vendor", type="ref"),
                    _field("product_class", product.get("product_class"),
                           f"{self.product_path(vi, vendor, pi)}.product_class", type="enum",
                           options=list(_PRODUCT_CLASSES)),
                    _field("pipeline_profile_id", product.get("pipeline_profile_id"),
                           f"{self.product_path(vi, vendor, pi)}.pipeline_profile_id", type="ref",
                           options=self.profile_ids(),
                           edit=_edit("bind_pipeline_profile", "pipeline_profile_id",
                                      product_id=product.get("product_id"), vendor_id=vendor.get("vendor_id"))),
                ],
            )
            for vi, vendor, pi, product in bound
        ]
        sections = [
            _section("Pipeline profile", [
                _id_field("pipeline_profile_id", pid, f"{base}.pipeline_profile_id", label="Profile id"),
                _derived("bound_product_count", "Products bound to it", len(bound), base, type="integer",
                         help="A profile may be bound by several products; each runs it with its own roles"),
            ]),
            _section("Bound products", [], product_rows),
        ]

        intents = profile.get("transaction_intents")
        sections.append(_section("Transaction intents", [], [
            _row(str(intent.get("intent_id")),
                 an._pv_intent(pid, intent.get("intent_id")) if intent.get("intent_id") else None,
                 self.intent_fields(pid, base, ii, intent, intents),
                 _actions(
                     _action("Add destination", "add_destination", "create", intent_id=intent.get("intent_id"), **ids),
                     _action("Delete intent", "delete_intent", "delete", intent_id=intent.get("intent_id"), **ids),
                 ))
            for ii, intent in _dicts(intents)
        ]))
        ledgers = profile.get("ledger_construction")
        sections.append(_section("Ledgers", [], [
            _row(str(ledger.get("ledger_ref")),
                 an._pv_ledger(pid, ledger.get("ledger_ref")) if ledger.get("ledger_ref") else None,
                 self.ledger_fields(pid, base, li, ledger, ledgers),
                 _actions(
                     _action("Rename ledger", "rename_ledger", "rename", ledger_ref=ledger.get("ledger_ref"), **ids),
                     _action("Delete ledger", "delete_ledger", "delete", ledger_ref=ledger.get("ledger_ref"), **ids),
                 ))
            for li, ledger in _dicts(ledgers)
        ]))
        containers = profile.get("value_container_construction")
        sections.append(_section("Value containers", [], [
            _row(str(container.get("container_ref")),
                 an._pv_container(pid, container.get("container_ref")) if container.get("container_ref") else None,
                 self.container_fields(pid, base, ci, container, containers),
                 _actions(
                     _action("Rename container", "rename_container", "rename",
                             container_ref=container.get("container_ref"), **ids),
                     _action("Delete container", "delete_container", "delete",
                             container_ref=container.get("container_ref"), **ids),
                 ))
            for ci, container in _dicts(containers)
        ]))
        postings = profile.get("posting_rules")
        sections.append(_section("Posting rules", [], [
            _row(f"{index + 1}. on {rule.get('trigger_id')}", an._pv_posting(pid, index),
                 self.posting_fields(pid, base, index, rule, postings, profile),
                 _actions(_action("Delete posting rule", "delete_posting_rule", "delete", index=index, **ids)))
            for index, rule in _dicts(postings)
        ]))
        transfers = profile.get("asset_transfer_rules")
        sections.append(_section("Asset transfers", [], [
            _row(f"{index + 1}. on {rule.get('trigger_id')}", an._pv_transfer(pid, index),
                 self.transfer_fields(pid, base, index, rule, transfers, profile),
                 _actions(_action("Delete asset transfer", "delete_asset_transfer", "delete", index=index, **ids)))
            for index, rule in _dicts(transfers)
        ]))
        fee_rows = []
        fee_seqs = profile.get("fee_sequences")
        for si, seq in _dicts(fee_seqs):
            for fi, fee in _dicts(seq.get("fees")):
                fields = [f for s in self.fee_sections(pid, base, fee_seqs, si, seq, fi, fee)[:3]
                          for f in s["fields"]]
                fee_rows.append(_row(
                    str(fee.get("fee_id")), an._pv_fee(pid, fee.get("fee_id")) if fee.get("fee_id") else None,
                    fields,
                    _actions(
                        _action("Rename fee", "rename_fee", "rename", fee_id=fee.get("fee_id"), **ids),
                        _action("Delete fee", "delete_fee", "delete", fee_id=fee.get("fee_id"), **ids),
                    )))
        sections.append(_section("Fees", [], fee_rows))
        demand_rows = []
        demand_seqs = profile.get("settlement_demand_sequences")
        for si, seq in _dicts(demand_seqs):
            for di, demand in _dicts(seq.get("settlement_demands")):
                demand_id = demand.get("settlement_demand_id")
                fields = [f for s in self.demand_sections(pid, base, demand_seqs, si, seq, di, demand)[:4]
                          for f in s["fields"]]
                demand_rows.append(_row(
                    str(demand_id), an._pv_demand(pid, demand_id) if demand_id else None, fields,
                    _actions(
                        _action("Rename demand", "rename_demand", "rename", settlement_demand_id=demand_id, **ids),
                        _action("Delete demand", "delete_settlement_demand", "delete",
                                settlement_demand_id=demand_id, **ids),
                    )))
        sections.append(_section("Settlement demands", [], demand_rows))
        policies = profile.get("settlement_payment_policies")
        sections.append(_section("Payment policies", [], [
            _row(str(policy.get("applies_to_category")),
                 an._pv_policy(pid, policy.get("applies_to_category") or "?"),
                 self.policy_fields(pid, base, index, policy, policies, profile),
                 _actions(_action("Delete payment policy", "delete_payment_policy", "delete",
                                  applies_to_category=policy.get("applies_to_category"), **ids)))
            for index, policy in _dicts(policies)
        ]))
        maps = profile.get("ledger_value_container_map")
        sections.append(_section("Ledger maps", [], [
            _row(str(row.get("ledger_ref")),
                 an._pv_ledger(pid, row.get("ledger_ref")) if row.get("ledger_ref") else None,
                 self.map_fields(pid, base, index, row, maps, profile),
                 _actions(_action("Delete ledger map", "delete_ledger_map", "delete",
                                  ledger_ref=row.get("ledger_ref"), **ids)))
            for index, row in _dicts(maps)
        ]))

        actions = _actions(
            _action("Rename profile", "rename_profile", "rename", **ids),
            _action("Clone profile", "clone_profile", "clone", **ids),
            _action("Delete profile", "delete_profile", "delete", **ids),
            _action("Add intent", "add_intent", "create", **ids),
            _action("Add ledger", "add_ledger", "create", **ids),
            _action("Add container", "add_container", "create", **ids),
            _action("Add posting rule", "add_posting_rule", "create", **ids),
            _action("Add asset transfer", "add_asset_transfer", "create", **ids),
            _action("Add fee sequence", "add_fee_sequence", "create", **ids),
            _action("Add fee", "add_fee", "create", **ids),
            _action("Add settlement demand sequence", "add_settlement_demand_sequence", "create", **ids),
            _action("Add settlement demand", "add_settlement_demand", "create", **ids),
            _action("Add payment policy", "add_payment_policy", "create", **ids),
            _action("Add ledger map", "add_ledger_map", "create", **ids),
        )
        return _payload(
            node["id"], "pipeline_profile", pid, str(pid), sections, actions, node.get("attrs"),
            self.agreed_shape([(vendor, product) for _, vendor, _, product in bound],
                              "every product bound to this profile has the shape"),
        )

    # ============================================================ pv nodes

    def pv_index(self) -> dict[str, tuple[Any, ...]]:
        """Every pipeline-view node id the document gives rise to, built with
        the analysis' own id builders, so no id is parsed back."""
        if self._pv is not None:
            return self._pv
        index: dict[str, tuple[Any, ...]] = {}
        triggers: list[tuple[int, Any]] = []
        for pi, profile in self.profiles():
            pid = profile.get("pipeline_profile_id")
            for li, ledger in _dicts(profile.get("ledger_construction")):
                if ledger.get("ledger_ref"):
                    index.setdefault(an._pv_ledger(pid, ledger["ledger_ref"]), ("pv_ledger", pi, li))
            for ci, container in _dicts(profile.get("value_container_construction")):
                if container.get("container_ref"):
                    index.setdefault(an._pv_container(pid, container["container_ref"]), ("pv_container", pi, ci))
            for ii, intent in _dicts(profile.get("transaction_intents")):
                iid = intent.get("intent_id")
                if not iid:
                    continue
                index.setdefault(an._pv_intent(pid, iid), ("pv_intent", pi, ii))
                for di, dest in _dicts(intent.get("destinations")):
                    role = dest.get("destination_role") or "?"
                    outgoing = dest.get("outgoing_intent_id") or "?"
                    index.setdefault(an._pv_destination(pid, iid, role), ("pv_destination", pi, ii, di))
                    index.setdefault(an._pv_outgoing(pid, outgoing), ("pv_outgoing_intent", pi, outgoing))
            for ri, rule in _dicts(profile.get("posting_rules")):
                index.setdefault(an._pv_posting(pid, ri), ("pv_posting", pi, ri))
                triggers.append((pi, rule.get("trigger_id")))
            for ri, rule in _dicts(profile.get("asset_transfer_rules")):
                index.setdefault(an._pv_transfer(pid, ri), ("pv_transfer", pi, ri))
                triggers.append((pi, rule.get("trigger_id")))
            for si, seq in _dicts(profile.get("fee_sequences")):
                for fi, fee in _dicts(seq.get("fees")):
                    if fee.get("fee_id"):
                        index.setdefault(an._pv_fee(pid, fee["fee_id"]), ("pv_fee", pi, si, fi))
                        triggers += [(pi, t) for t in (fee.get("trigger_ids") or [])]
            for si, seq in _dicts(profile.get("settlement_demand_sequences")):
                for di, demand in _dicts(seq.get("settlement_demands")):
                    if demand.get("settlement_demand_id"):
                        index.setdefault(an._pv_demand(pid, demand["settlement_demand_id"]),
                                         ("pv_settlement_demand", pi, si, di))
                        triggers += [(pi, t) for t in (demand.get("trigger_ids") or [])]
            for qi, policy in _dicts(profile.get("settlement_payment_policies")):
                index.setdefault(an._pv_policy(pid, policy.get("applies_to_category") or "?"),
                                 ("pv_settlement_policy", pi, qi))
        # A trigger no destination of the profile emits is shown by the
        # analysis as an external outgoing-intent node of that profile.
        profiles = dict(self.profiles())
        for pi, trigger in triggers:
            if isinstance(trigger, str) and trigger:
                pid = profiles[pi].get("pipeline_profile_id")
                index.setdefault(an._pv_outgoing(pid, trigger), ("pv_outgoing_intent", pi, trigger))
        self._pv = index
        return index

    def pv(self, node: dict[str, Any], located: tuple[Any, ...]) -> dict[str, Any]:
        kind, pi = located[0], located[1]
        profile = dict(self.profiles())[pi]
        pid = profile.get("pipeline_profile_id")
        base = self.profile_path(pi)
        ids = {"pipeline_profile_id": pid}
        raw = node.get("attrs")
        profile_field = _field("pipeline_profile_id", pid, f"{base}.pipeline_profile_id", type="ref",
                               help="The profile that authors this rule")
        profile_row = _row(f"Profile {pid}", an._profile_node_id(pid), [profile_field])

        if kind == "pv_intent":
            intents = profile.get("transaction_intents")
            ii = located[2]
            intent = intents[ii]
            intent_id = intent.get("intent_id")
            intent_path = _at(base, "transaction_intents", intents, ii)
            dest_rows = [
                _row(f"{dest.get('destination_role')} ({dest.get('outgoing_intent_id')})",
                     an._pv_destination(pid, intent_id, dest.get("destination_role") or "?"),
                     self.destination_fields(pid, intent_path, intent, di, dest),
                     _actions(_action("Delete destination", "delete_destination", "delete",
                                      intent_id=intent_id, index=di, **ids)))
                for di, dest in _dicts(intent.get("destinations"))
            ]
            return _payload(
                node["id"], kind, intent_id, f"Intent {intent_id}",
                [
                    _section("Transaction intent", self.intent_fields(pid, base, ii, intent, intents)),
                    _section("Destinations", [], dest_rows),
                    _section("Rules this intent triggers", [], self.trigger_rows(pid, base, profile, intent_id)),
                    _section("Profile", [], [profile_row]),
                ],
                _actions(
                    _action("Add destination", "add_destination", "create", intent_id=intent_id, **ids),
                    _action("Replace destinations", "update_intent", "update", intent_id=intent_id, **ids),
                    _action("Delete intent", "delete_intent", "delete", intent_id=intent_id, **ids),
                ),
                raw,
            )

        if kind == "pv_destination":
            intents = profile.get("transaction_intents")
            ii, di = located[2], located[3]
            intent = intents[ii]
            intent_id = intent.get("intent_id")
            intent_path = _at(base, "transaction_intents", intents, ii)
            # Two destinations of one intent to the same role share a node id;
            # the analysis node that was found says which outgoing id it is.
            wanted = (raw or {}).get("outgoing_intent_id")
            role = intent["destinations"][di].get("destination_role") or "?"
            for dj, candidate in _dicts(intent.get("destinations")):
                if ((candidate.get("destination_role") or "?") == role
                        and (candidate.get("outgoing_intent_id") or "?") == wanted):
                    di = dj
                    break
            dest = intent["destinations"][di]
            return _payload(
                node["id"], kind, f"{intent_id} -> {dest.get('destination_role')}",
                f"Destination {dest.get('destination_role')} ({dest.get('outgoing_intent_id')})",
                [
                    _section("Destination", [
                        _field("intent_id", intent_id, f"{intent_path}.intent_id", type="ref",
                               help="The incoming intent this destination forwards"),
                        *self.destination_fields(pid, intent_path, intent, di, dest),
                    ]),
                    _section("Profile", [], [profile_row]),
                ],
                _actions(
                    _action("Edit destination", "update_destination", "update",
                            intent_id=intent_id, index=di, **ids),
                    _action("Delete destination", "delete_destination", "delete",
                            intent_id=intent_id, index=di, **ids),
                ),
                raw,
            )

        if kind == "pv_outgoing_intent":
            outgoing = located[2]
            emit_rows = []
            intents = profile.get("transaction_intents")
            for ii, intent in _dicts(intents):
                intent_path = _at(base, "transaction_intents", intents, ii)
                for di, dest in _dicts(intent.get("destinations")):
                    if (dest.get("outgoing_intent_id") or "?") != outgoing or not intent.get("intent_id"):
                        continue
                    emit_rows.append(_row(
                        f"{intent.get('intent_id')} -> {dest.get('destination_role')}",
                        an._pv_destination(pid, intent.get("intent_id"), dest.get("destination_role") or "?"),
                        self.destination_fields(pid, intent_path, intent, di, dest)))
            return _payload(
                node["id"], kind, outgoing, f"Outgoing intent {outgoing}",
                [
                    _section("Outgoing intent", [
                        _field("outgoing_intent_id", outgoing, f"{base}#outgoing_intent_id:{outgoing}",
                               type="string",
                               help="The intent id a destination relabels into, or a trigger id this "
                                    "profile uses; it is edited on the destination that emits it"),
                        _derived("external", "Defined outside this profile", not emit_rows,
                                 f"{base}#outgoing:{outgoing}", type="boolean",
                                 help="True when no destination of this profile emits the id: a rule of "
                                      "this profile is triggered by an id another profile emits"),
                    ]),
                    _section("Emitted by", [], emit_rows),
                    _section("Rules it triggers in this profile", [],
                             self.trigger_rows(pid, base, profile, outgoing)),
                    _section("Profile", [], [profile_row]),
                ],
                [], raw,
            )

        if kind == "pv_ledger":
            ledgers = profile.get("ledger_construction")
            li = located[2]
            ledger = ledgers[li]
            ref = ledger.get("ledger_ref")
            use_rows = []
            postings = profile.get("posting_rules")
            for index, rule in _dicts(postings):
                if ref in (rule.get("source_ledger_ref"), rule.get("destination_ledger_ref")):
                    side = "from" if rule.get("source_ledger_ref") == ref else "to"
                    use_rows.append(_row(
                        f"Posting rule {index + 1} ({side} this ledger, on {rule.get('trigger_id')})",
                        an._pv_posting(pid, index),
                        self.posting_fields(pid, base, index, rule, postings, profile)))
            maps = profile.get("ledger_value_container_map")
            for index, row in _dicts(maps):
                if row.get("ledger_ref") == ref:
                    use_rows.append(_row("Ledger map", self.container_node((pi, profile), row.get("container_ref")),
                                         self.map_fields(pid, base, index, row, maps, profile)))
            return _payload(
                node["id"], kind, ref, f"Ledger {ref}",
                [
                    _section("Ledger", self.ledger_fields(pid, base, li, ledger, ledgers)),
                    _section("Rules that use it", [], use_rows),
                    _section("Profile", [], [profile_row]),
                ],
                _actions(
                    _action("Edit ledger", "update_ledger", "update", ledger_ref=ref, **ids),
                    _action("Rename ledger", "rename_ledger", "rename", ledger_ref=ref, **ids),
                    _action("Delete ledger", "delete_ledger", "delete", ledger_ref=ref, **ids),
                    _action("Map to a container or claim", "add_ledger_map", "create", ledger_ref=ref, **ids),
                ),
                raw,
            )

        if kind == "pv_container":
            containers = profile.get("value_container_construction")
            ci = located[2]
            container = containers[ci]
            ref = container.get("container_ref")
            scoped = m.is_holder_scoped_pattern(str(container.get("path_pattern") or ""))
            use_rows = []
            transfers = profile.get("asset_transfer_rules")
            for index, rule in _dicts(transfers):
                if ref in (rule.get("source_container_ref"), rule.get("destination_container_ref")):
                    side = "from" if rule.get("source_container_ref") == ref else "to"
                    use_rows.append(_row(
                        f"Asset transfer {index + 1} ({side} this container, on {rule.get('trigger_id')})",
                        an._pv_transfer(pid, index),
                        self.transfer_fields(pid, base, index, rule, transfers, profile)))
            policies = profile.get("settlement_payment_policies")
            for index, policy in _dicts(policies):
                if policy.get("source_container_ref") == ref:
                    use_rows.append(_row(
                        f"Payment policy {policy.get('applies_to_category')}",
                        an._pv_policy(pid, policy.get("applies_to_category") or "?"),
                        self.policy_fields(pid, base, index, policy, policies, profile)))
            maps = profile.get("ledger_value_container_map")
            for index, row in _dicts(maps):
                if row.get("container_ref") == ref:
                    use_rows.append(_row(
                        f"Ledger map of {row.get('ledger_ref')}",
                        an._pv_ledger(pid, row.get("ledger_ref")) if row.get("ledger_ref") else None,
                        self.map_fields(pid, base, index, row, maps, profile)))
            opening_rows = []
            for vi, vendor, ppi, product in self.products_bound_to(pid):
                p_path = self.product_path(vi, vendor, ppi)
                p_ids = {"product_id": product.get("product_id"), "vendor_id": vendor.get("vendor_id")}
                node_id = an._product_node_id(vendor.get("vendor_id"), product.get("product_id"))
                name = str(product.get("product_label") or product.get("product_id"))
                if product.get("balance_container_ref") == ref:
                    use_rows.append(_row(f"Balance container of {name}", node_id, [
                        _field("balance_container_ref", ref, f"{p_path}.balance_container_ref", type="ref",
                               edit=_edit("update_product", "balance_container_ref", **p_ids))]))
                openings = d.container_openings(product)
                authored = next(((oi, row) for oi, row in _dicts(openings) if row.get("container_ref") == ref), None)
                if authored is None:
                    o_path = f"{p_path}.pipeline_role_bindings.value_container_balances[{ref}]"
                    amount, currency = None, None
                else:
                    o_path = _at(f"{p_path}.pipeline_role_bindings", "value_container_balances", openings, authored[0])
                    amount, currency = authored[1].get("opening_amount"), authored[1].get("currency")
                o_ids = {**p_ids, "container_ref": ref}
                fields = [_field(
                    "opening_amount", amount, f"{o_path}.opening_amount", type="number",
                    edit=None if scoped else _edit("set_container_opening", "opening_amount", **o_ids),
                    help=("A context-scoped container takes no opening row" if scoped
                          else "The opening amount this product authors for the container; none opens at zero"))]
                if authored is not None:
                    fields.append(_field(
                        "currency", currency, f"{o_path}.currency",
                        edit=(_edit("set_container_opening", "currency", **o_ids, opening_amount=amount)
                              if _number(amount) is not None and not scoped else None)))
                opening_rows.append(_row(
                    name, node_id, fields,
                    _actions(_action("Clear container opening", "clear_container_opening", "delete", **o_ids))
                    if authored is not None else []))
            return _payload(
                node["id"], kind, ref, f"Container {ref}",
                [
                    _section("Value container", self.container_fields(pid, base, ci, container, containers)),
                    _section("Opening amounts by product", [], opening_rows),
                    _section("Rules that use it", [], use_rows),
                    _section("Profile", [], [profile_row]),
                ],
                _actions(
                    _action("Edit container", "update_container", "update", container_ref=ref, **ids),
                    _action("Rename container", "rename_container", "rename", container_ref=ref, **ids),
                    _action("Delete container", "delete_container", "delete", container_ref=ref, **ids),
                ),
                raw,
            )

        if kind == "pv_posting":
            rules = profile.get("posting_rules")
            index = located[2]
            rule = rules[index]
            return _payload(
                node["id"], kind, f"posting_rules[{index}]",
                f"Posting rule {index + 1} (on {rule.get('trigger_id')})",
                [
                    _section("Posting rule", self.posting_fields(pid, base, index, rule, rules, profile)),
                    _section("Profile", [], [profile_row]),
                ],
                _actions(
                    _action("Edit posting rule", "update_posting_rule", "update", index=index, **ids),
                    _action("Delete posting rule", "delete_posting_rule", "delete", index=index, **ids),
                ),
                raw,
            )

        if kind == "pv_transfer":
            rules = profile.get("asset_transfer_rules")
            index = located[2]
            rule = rules[index]
            return _payload(
                node["id"], kind, f"asset_transfer_rules[{index}]",
                f"Asset transfer {index + 1} (on {rule.get('trigger_id')})",
                [
                    _section("Asset transfer", self.transfer_fields(pid, base, index, rule, rules, profile)),
                    _section("Profile", [], [profile_row]),
                ],
                _actions(
                    _action("Edit asset transfer", "update_asset_transfer", "update", index=index, **ids),
                    _action("Delete asset transfer", "delete_asset_transfer", "delete", index=index, **ids),
                ),
                raw,
            )

        if kind == "pv_fee":
            seqs = profile.get("fee_sequences")
            si, fi = located[2], located[3]
            seq = seqs[si]
            fee = seq["fees"][fi]
            fee_id = fee.get("fee_id")
            f_ids = {**ids, "fee_id": fee_id}
            return _payload(
                node["id"], kind, fee_id, f"Fee {fee_id}",
                [
                    *self.fee_sections(pid, base, seqs, si, seq, fi, fee),
                    _section("Rules this fee triggers", [], self.trigger_rows(pid, base, profile, fee_id)),
                    _section("Profile", [], [profile_row]),
                ],
                _actions(
                    _action("Edit fee", "update_fee", "update", **f_ids),
                    _action("Set price", "set_fee_price", "update", **f_ids),
                    _action("Set parties", "set_fee_parties", "update", **f_ids),
                    _action("Set payment terms", "set_payment_terms", "update", **f_ids),
                    _action("Add non-payment step", "add_non_payment_step", "create", **f_ids),
                    _action("Replace non-payment sequence", "set_non_payment_sequence", "update", **f_ids),
                    _action("Rename fee", "rename_fee", "rename", **f_ids),
                    _action("Delete fee", "delete_fee", "delete", **f_ids),
                ),
                raw,
            )

        if kind == "pv_settlement_demand":
            seqs = profile.get("settlement_demand_sequences")
            si, di = located[2], located[3]
            seq = seqs[si]
            demand = seq["settlement_demands"][di]
            demand_id = demand.get("settlement_demand_id")
            d_ids = {**ids, "settlement_demand_id": demand_id}
            return _payload(
                node["id"], kind, demand_id, f"Settlement demand {demand_id}",
                [
                    *self.demand_sections(pid, base, seqs, si, seq, di, demand),
                    _section("Rules this demand triggers when paid", [],
                             self.trigger_rows(pid, base, profile, demand_id)),
                    _section("Profile", [], [profile_row]),
                ],
                _actions(
                    _action("Edit settlement demand", "update_settlement_demand", "update", **d_ids),
                    _action("Set price", "set_demand_price", "update", **d_ids),
                    _action("Set parties", "set_demand_parties", "update", **d_ids),
                    _action("Set netting", "set_demand_netting", "update", **d_ids),
                    _action("Set payment terms", "set_payment_terms", "update", **d_ids),
                    _action("Add non-payment step", "add_non_payment_step", "create", **d_ids),
                    _action("Replace non-payment sequence", "set_non_payment_sequence", "update", **d_ids),
                    _action("Rename demand", "rename_demand", "rename", **d_ids),
                    _action("Delete demand", "delete_settlement_demand", "delete", **d_ids),
                ),
                raw,
            )

        if kind == "pv_settlement_policy":
            policies = profile.get("settlement_payment_policies")
            index = located[2]
            policy = policies[index]
            category = policy.get("applies_to_category")
            q_ids = {**ids, "applies_to_category": category}
            return _payload(
                node["id"], kind, category, f"Payment policy {category}",
                [
                    _section("Payment policy", self.policy_fields(pid, base, index, policy, policies, profile)),
                    _section("Profile", [], [profile_row]),
                ],
                _actions(
                    _action("Edit payment policy", "update_payment_policy", "update", **q_ids),
                    _action("Delete payment policy", "delete_payment_policy", "delete", **q_ids),
                ),
                raw,
            )

        return _generic(node)

    # ================================================================ nodes

    def node(self, node: dict[str, Any]) -> dict[str, Any]:
        node_id, kind = node.get("id"), node.get("kind")
        if kind == "vendor":
            for vi, vendor in self.vendors():
                if vendor.get("vendor_id") and an._vendor_node_id(vendor["vendor_id"]) == node_id:
                    return self.vendor(node, vi, vendor)
        elif kind == "product":
            for vi, vendor, pi, product in self.products():
                if (vendor.get("vendor_id") and product.get("product_id")
                        and an._product_node_id(vendor["vendor_id"], product["product_id"]) == node_id):
                    return self.product(node, vi, vendor, pi, product)
        elif kind == "pop":
            for index, pop in self.pops():
                if pop.get("pop_id") and an._pop_node_id(pop["pop_id"]) == node_id:
                    return self.pop(node, index, pop)
        elif kind == "region":
            for index, region in self.regions():
                if region.get("region_id") and an._region_node_id(region["region_id"]) == node_id:
                    return self.region(node, index, region)
        elif kind == "calendar":
            for index, calendar in self.calendars():
                if calendar.get("calendar_id") and an._calendar_node_id(calendar["calendar_id"]) == node_id:
                    return self.calendar(node, index, calendar)
        elif kind == "pipeline_profile":
            for index, profile in self.profiles():
                if an._profile_node_id(profile["pipeline_profile_id"]) == node_id:
                    return self.profile(node, index, profile)
        else:
            located = self.pv_index().get(str(node_id))
            if located is not None:
                return self.pv(node, located)
        return _generic(node)

    # ================================================================ edges

    def split_node(self, node_id: str) -> Optional[tuple[str, tuple[Any, ...]]]:
        """Which vendor, product or Pop of the document a topology node id names."""
        for vi, vendor in self.vendors():
            if vendor.get("vendor_id") and an._vendor_node_id(vendor["vendor_id"]) == node_id:
                return "vendor", (vi, vendor)
        for hit in self.products():
            if (hit[1].get("vendor_id") and hit[3].get("product_id")
                    and an._product_node_id(hit[1]["vendor_id"], hit[3]["product_id"]) == node_id):
                return "product", hit
        for index, pop in self.pops():
            if pop.get("pop_id") and an._pop_node_id(pop["pop_id"]) == node_id:
                return "pop", (index, pop)
        for index, region in self.regions():
            if region.get("region_id") and an._region_node_id(region["region_id"]) == node_id:
                return "region", (index, region)
        for index, calendar in self.calendars():
            if calendar.get("calendar_id") and an._calendar_node_id(calendar["calendar_id"]) == node_id:
                return "calendar", (index, calendar)
        for index, profile in self.profiles():
            if an._profile_node_id(profile["pipeline_profile_id"]) == node_id:
                return "pipeline_profile", (index, profile)
        return None

    def edge(self, source: str, target: str, kind: str, edges: list[dict[str, Any]]) -> dict[str, Any]:
        key = f"{source}->{target}:{kind}"
        raw: dict[str, Any]
        if len(edges) == 1:
            raw = edges[0].get("attrs") or {}
        else:
            raw = {"edges": [e.get("attrs") or {} for e in edges]}
        src, tgt = self.split_node(source), self.split_node(target)

        def done(payload_kind: str, entity_id: Any, title: str, sections: list[dict[str, Any]],
                 actions: list[dict[str, Any]]) -> dict[str, Any]:
            payload = _payload(key, payload_kind, entity_id, title, sections, actions, raw)
            payload["edge"] = {"source": source, "target": target, "kind": kind}
            return payload

        if kind in ("linked_to", "spends_at") and src and tgt and src[0] == "pop" and tgt[0] == "product":
            index, pop = src[1]
            _, vendor, _, product = tgt[1]
            list_key = "product_links" if kind == "linked_to" else "channel_links"
            what = "Product link" if kind == "linked_to" else "Channel link"
            for li, link in _dicts(pop.get(list_key)):
                if link.get("vendor_id") == vendor.get("vendor_id") and link.get("product_id") == product.get("product_id"):
                    pop_name = pop.get("pop_label") or pop.get("pop_id")
                    product_name = product.get("product_label") or product.get("product_id")
                    return done(
                        _EDGE_KINDS[kind], f"{pop.get('pop_id')} -> {vendor.get('vendor_id')}/{product.get('product_id')}",
                        f"{what}: {pop_name} -> {product_name}",
                        [
                            _section(what, [
                                _field("pop_id", pop.get("pop_id"), f"{self.pop_path(index)}.pop_id",
                                       label="Pop", type="ref", help="The Pop that holds the link"),
                                *self.link_fields(pop, self.pop_path(index), list_key, li, link),
                            ]),
                        ],
                        self.link_actions(pop, list_key, link),
                    )

        if kind == "role_binding" and src and src[0] == "product":
            vi, vendor, pi, product = src[1]
            path = self.product_path(vi, vendor, pi)
            ids = {"product_id": product.get("product_id"), "vendor_id": vendor.get("vendor_id")}
            rows = []
            for role, selector in d.entity_roles(product).items():
                if not isinstance(selector, dict) or selector.get("local"):
                    continue
                reached = self.binding_node(selector)
                if reached != target:
                    continue
                role_path = f"{path}.pipeline_role_bindings.entity_roles.{role}"
                rows.append(_row(str(role), target, [
                    _field("role", role, f"{role_path}#role", type="string",
                           help="The role name is the key of the binding"),
                    _field("selector", selector, role_path, type="object",
                           edit=_edit("set_role_binding", "selector", role=role, **ids)),
                ], _actions(_action("Clear role binding", "clear_role_binding", "delete", role=role, **ids))))
            if rows:
                name = product.get("product_label") or product.get("product_id")
                return done(
                    "role_binding", f"{product.get('product_id')} -> {target}",
                    f"Role binding: {name} ({', '.join(r['title'] for r in rows)})",
                    [
                        _section("Role binding", [
                            _field("product_id", product.get("product_id"), f"{path}.product_id",
                                   label="Binding product", type="ref",
                                   help="The product whose pipeline_role_bindings name the target"),
                            _derived("role_count", "Roles bound to this target", len(rows), path, type="integer",
                                     help="One product may bind several roles to the same target"),
                        ], rows),
                    ],
                    _actions(_action("Set role binding", "set_role_binding", "update", **ids)),
                )

        if kind == "binds_profile" and src and src[0] == "product":
            vi, vendor, pi, product = src[1]
            path = self.product_path(vi, vendor, pi)
            ids = {"product_id": product.get("product_id"), "vendor_id": vendor.get("vendor_id")}
            unbind = _action("Unbind pipeline profile", "bind_pipeline_profile", "delete", unbind=True, **ids)
            return done(
                "binds_profile", f"{product.get('product_id')} -> {product.get('pipeline_profile_id')}",
                f"Profile binding: {product.get('product_label') or product.get('product_id')}",
                [_section("Profile binding", [
                    _field("product_id", product.get("product_id"), f"{path}.product_id", label="Product",
                           type="ref", help="The product that runs the profile"),
                    _field("pipeline_profile_id", product.get("pipeline_profile_id"),
                           f"{path}.pipeline_profile_id", type="ref", options=self.profile_ids(),
                           edit=_edit("bind_pipeline_profile", "pipeline_profile_id", **ids)),
                ])],
                _actions(_action("Bind another profile", "bind_pipeline_profile", "update", **ids), unbind),
            )

        if kind == "owns" and src and tgt and src[0] == "vendor" and tgt[0] == "product":
            vi, vendor, pi, product = tgt[1]
            path = self.product_path(vi, vendor, pi)
            ids = {"product_id": product.get("product_id"), "vendor_id": vendor.get("vendor_id")}
            return done(
                "owns", f"{vendor.get('vendor_id')}/{product.get('product_id')}",
                f"{vendor.get('vendor_label') or vendor.get('vendor_id')} owns "
                f"{product.get('product_label') or product.get('product_id')}",
                [_section("Ownership", [
                    _field("vendor_id", vendor.get("vendor_id"), f"{self.vendor_path(vi)}.vendor_id",
                           label="Vendor", type="ref", help="The vendor that owns the product"),
                    _field("product_id", product.get("product_id"), f"{path}.product_id", label="Product",
                           type="ref", help="A product belongs to one vendor; clone it onto another to move it"),
                ])],
                _actions(
                    _action("Clone product", "clone_product", "clone", **ids),
                    _action("Delete product", "delete_product", "delete", **ids),
                ),
            )

        if kind == "in_region" and src and src[0] in ("vendor", "pop"):
            index, entity = src[1]
            if src[0] == "vendor":
                path, ids, op, clear_op = self.vendor_path(index), {"vendor_id": entity.get("vendor_id")}, "update_vendor", "set_vendor_region"
                name = entity.get("vendor_label") or entity.get("vendor_id")
            else:
                path, ids, op, clear_op = self.pop_path(index), {"pop_id": entity.get("pop_id")}, "update_pop", "set_pop_region"
                name = entity.get("pop_label") or entity.get("pop_id")
            return done(
                "in_region", f"{name} -> {entity.get('region_id')}", f"Region of {name}",
                [_section("Region", [
                    _field("region_id", entity.get("region_id"), f"{path}.region_id", type="ref",
                           options=self.region_ids(), edit=_edit(op, "region_id", **ids)),
                ])],
                _actions(_action("Remove from region", clear_op, "delete", clear=True, **ids)),
            )

        if kind == "uses_calendar" and src and src[0] == "region":
            index, region = src[1]
            path = _at("", "regions", self.doc.get("regions"), index)
            ids = {"region_id": region.get("region_id")}
            return done(
                "uses_calendar", f"{region.get('region_id')} -> {region.get('calendar_id')}",
                f"Calendar of {region.get('label') or region.get('region_id')}",
                [_section("Calendar", [
                    _field("calendar_id", region.get("calendar_id"), f"{path}.calendar_id", type="ref",
                           options=self.calendar_ids(), edit=_edit("update_region", "calendar_id", **ids)),
                ])],
                _actions(_action("Edit region", "update_region", "update", **ids)),
            )

        if kind == "holds_claim_at" and src and tgt and tgt[0] == "product":
            cvi, cvendor, cpi, custodian = tgt[1]
            c_path = self.product_path(cvi, cvendor, cpi)
            c_ids = {"product_id": custodian.get("product_id"), "vendor_id": cvendor.get("vendor_id")}
            openings = custodian.get("deposit_opening_balances")

            def opening_field(holder_id: Any, claim_ref: Any) -> dict[str, Any]:
                value, path = None, f"{c_path}.deposit_opening_balances[{holder_id}/{claim_ref}].opening_amount"
                for ri, row in _dicts(openings):
                    if row.get("holder_id") == holder_id and row.get("claim_ref") == claim_ref:
                        value = row.get("opening_amount")
                        path = _at(c_path, "deposit_opening_balances", openings, ri) + ".opening_amount"
                        break
                return _field("opening_amount", value, path, label="Opening amount at the custodian",
                              type="number",
                              edit=_edit("set_deposit_opening", "opening_amount", **c_ids,
                                         holder_id=holder_id, claim_ref=claim_ref))

            if src[0] == "pop":
                index, pop = src[1]
                own = pop.get("own_funds") if isinstance(pop.get("own_funds"), dict) else {}
                own_path = f"{self.pop_path(index)}.own_funds"
                p_ids = {"pop_id": pop.get("pop_id")}
                claim_ref = own.get("claim_ref", m.DEFAULT_POP_CLAIM_REF)
                return done(
                    "holds_claim_at", f"{pop.get('pop_id')} -> {custodian.get('product_id')}",
                    f"Claim of {pop.get('pop_label') or pop.get('pop_id')} at "
                    f"{custodian.get('product_label') or custodian.get('product_id')}",
                    [_section("Claim at the custodian", [
                        _field("custodian_product", own.get("custodian_product"), f"{own_path}.custodian_product",
                               type="ref", options=self.custodian_refs(),
                               edit=_edit("set_own_funds", "custodian_product", **p_ids)),
                        _field("cash_share", own.get("cash_share"), f"{own_path}.cash_share",
                               edit=_edit("set_own_funds", "cash_share", **p_ids)),
                        _field("claim_ref", own.get("claim_ref"), f"{own_path}.claim_ref",
                               edit=_edit("set_own_funds", "claim_ref", **p_ids)),
                        opening_field(pop.get("pop_id"), claim_ref),
                    ])],
                    _actions(
                        _action("Bind another custodian", "bind_pop_custodian", "update", **p_ids),
                        _action("Unbind custodian", "unbind_pop_custodian", "delete", **p_ids),
                    ),
                )
            if src[0] == "product":
                vi, vendor, pi, product = src[1]
                path = self.product_path(vi, vendor, pi)
                ids = {"product_id": product.get("product_id"), "vendor_id": vendor.get("vendor_id")}
                rows = []
                for ci, claim in _dicts(product.get("claims")):
                    named = self.role_target(vendor, product, claim.get("custodian_role"))
                    if named is None or named[3] is not custodian:
                        continue
                    cl_path = _at(path, "claims", product.get("claims"), ci)
                    rows.append(_row(str(claim.get("claim_ref")), None, [
                        _field("claim_ref", claim.get("claim_ref"), f"{cl_path}.claim_ref", type="string",
                               help="A claim is declared whole; clear it and set another to change it"),
                        _field("custodian_role", claim.get("custodian_role"), f"{cl_path}.custodian_role",
                               type="string", help="The role this product binds to the custodian"),
                        opening_field(product.get("product_id"), claim.get("claim_ref")),
                    ], _actions(_action(
                        "Clear claim", "clear_product_claim", "delete", claim_ref=claim.get("claim_ref"),
                        custodian_role=claim.get("custodian_role"), **ids))))
                if rows:
                    return done(
                        "holds_claim_at", f"{product.get('product_id')} -> {custodian.get('product_id')}",
                        f"Claims of {product.get('product_label') or product.get('product_id')} at "
                        f"{custodian.get('product_label') or custodian.get('product_id')}",
                        [_section("Claims at the custodian", [
                            _field("product_id", product.get("product_id"), f"{path}.product_id",
                                   label="Holder", type="ref", help="The product that holds the claims"),
                            _derived("claim_count", "Claims held here", len(rows), path, type="integer",
                                     help="One product may hold several claims at the same custodian"),
                        ], rows)],
                        _actions(_action("Set claim", "set_product_claim", "create", **ids)),
                    )

        # Any other edge the analysis holds: its attrs as labeled fields.
        fields = [
            _field("source", source, f"{key}#source", label="From", type="ref"),
            _field("target", target, f"{key}#target", label="To", type="ref"),
            _field("kind", kind, f"{key}#kind", label="Connection", type="string"),
        ]
        attrs = edges[0].get("attrs") or {}
        fields += [_field(str(k), v, f"{key}#{k}") for k, v in attrs.items()]
        return done(_EDGE_KINDS.get(kind, kind), key, f"{kind}: {source} -> {target}",
                    [_section("Connection", fields)], [])


def _generic(node: dict[str, Any]) -> dict[str, Any]:
    """A node the analysis holds and the document does not author as an
    entity of its own (a jump-target stub of another profile): its label and
    attrs as labeled read-only fields."""
    node_id = str(node.get("id"))
    attrs = node.get("attrs") if isinstance(node.get("attrs"), dict) else {}
    fields = [
        _field("label", node.get("label"), f"{node_id}#label", type="string"),
        _field("kind", node.get("kind"), f"{node_id}#kind", label="Kind", type="string"),
    ]
    fields += [_field(str(k), v, f"{node_id}#{k}") for k, v in attrs.items()]
    return _payload(node_id, str(node.get("kind")), node.get("label"), str(node.get("label") or node_id),
                    [_section("Details", fields)], [], attrs)


# ================================================================== lookups


def _find_node(analysis: dict[str, Any], node_id: str) -> Optional[dict[str, Any]]:
    """The analysis node with that id. A per-profile jump-target stub carries
    the id of a node another profile owns; the owning node wins."""
    graph = analysis.get("graph") or {}
    for node in graph.get("nodes") or []:
        if node.get("id") == node_id:
            return node
    stub: Optional[dict[str, Any]] = None
    views = analysis.get("pipeline_views") or []
    aggregate = analysis.get("pipeline_aggregate") or {}
    for nodes in [v.get("nodes") or [] for v in views] + [aggregate.get("nodes") or []]:
        for node in nodes:
            if node.get("id") != node_id:
                continue
            if (node.get("attrs") or {}).get("stub_for_profile_id"):
                stub = stub or node
                continue
            return node
    return stub


def _find_edges(analysis: dict[str, Any], source: str, target: str, kind: str) -> list[dict[str, Any]]:
    graph = analysis.get("graph") or {}
    views = analysis.get("pipeline_views") or []
    aggregate = analysis.get("pipeline_aggregate") or {}
    for edges in [graph.get("edges") or [], aggregate.get("edges") or []] + [v.get("edges") or [] for v in views]:
        found = [e for e in edges
                 if e.get("source") == source and e.get("target") == target and e.get("kind") == kind]
        if found:
            return found
    return []


def _require_doc(session: Any) -> dict[str, Any]:
    doc = getattr(session, "doc", None)
    if not isinstance(doc, dict):
        raise EditorError(
            409, "document_unparsed",
            "the draft text does not parse as a YAML mapping, so it has no fields to show; open the "
            "corrected text as a new session",
            session_id=getattr(session, "session_id", None))
    return doc


def inspect_node(session: Any, node_id: str) -> dict[str, Any]:
    """The labeled fields of one node of the session's analysis."""
    doc = _require_doc(session)
    analysis = session.analysis if isinstance(session.analysis, dict) else {}
    node = _find_node(analysis, node_id) if isinstance(node_id, str) else None
    if node is None:
        raise EditorError(
            404, "node_not_found", f"the draft has no node '{node_id}'",
            session_id=getattr(session, "session_id", None), node_id=node_id)
    return _Inspector(doc, analysis).node(node)


def inspect_edge(session: Any, source: str, target: str, kind: str) -> dict[str, Any]:
    """The labeled fields of one edge of the session's analysis: a Pop's
    product link or channel link, a role binding, a profile binding, and the
    other topology edges."""
    doc = _require_doc(session)
    analysis = session.analysis if isinstance(session.analysis, dict) else {}
    edges = _find_edges(analysis, source, target, kind)
    if not edges:
        raise EditorError(
            404, "node_not_found", f"the draft has no edge '{source}' -> '{target}' of kind '{kind}'",
            session_id=getattr(session, "session_id", None),
            edge={"source": source, "target": target, "kind": kind})
    return _Inspector(doc, analysis).edge(source, target, kind, edges)
