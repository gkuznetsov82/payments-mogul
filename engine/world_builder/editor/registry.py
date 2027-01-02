"""Operation registry of the World Builder editor (spec 97 §Operation catalog).

Every edit is a named operation. An operation the registry does not name is
rejected. A family module registers its operations with the `operation`
decorator; `catalog()` is what `GET /session/{id}/operations`, the MCP tool
`list_operations` and the in-app assistant all read, so there is one catalog.

A handler receives an `OpContext` and the validated argument mapping. It
mutates `ctx.doc` (the working copy of the parsed document) in place and
raises `OperationError` when it cannot. It never validates the world: the
loader does that after the batch.

A kit is an operation whose handler applies primitives through
`ctx.apply(name, args)`. Each primitive it applies is recorded in
`ctx.expanded`, so the preview shows the expanded batch (spec 97 §Kits).
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence

from engine.config.models import CUSTODIAN_PRODUCT_CLASS
from engine.world_builder.editor.errors import OperationError, PathTrial


# ----------------------------------------------------------------- param schemas
#
# Parameters are JSON Schema property objects, so the same declaration feeds
# the REST catalog, the MCP tool schema and the UI form. Only the subset below
# is used.
#
# Checked by `check_arguments`: type (string | number | integer | boolean |
# object | array, or a list of those), enum, items, properties, required,
# additionalProperties (`False`: an object with a fixed shape refuses a key it
# does not declare; a schema: a map whose keys the author names, each value
# checked against it), anyOf (the money forms; text given as a string or as
# an integer).
#
# Published and not checked: description, default (a handler applies its own
# defaults), propertyNames (what the key of a map is) and the `x-` keys below.
# They tell a generated form which control an argument takes (spec 97 §Editor
# UI); an operation still refuses what it cannot apply.
#
#   x-ref          the argument names an entity of the draft: {kind, ...}
#   x-new-id       the argument is the id of an entity the operation creates
#   x-choice       alternatives among the keys of one object
#   x-shape        a named shape: "money", "role_selector", "text"
#   x-when         the argument applies only while other arguments hold values
#   x-required     required though `required` does not list it: true, or a
#                  condition like x-when
#   x-any-of       groups of keys of one object of which at least one is given
#   x-money-fact   a money fact a kit requires (spec 97 §Kits)
#   x-from-document  what a kit reads from the draft when the argument is omitted
#   x-open-shape   a value whose shape chapter 40 leaves open (raw JSON)

STRING = {"type": "string"}
NUMBER = {"type": "number"}
INTEGER = {"type": "integer"}
BOOLEAN = {"type": "boolean"}
#: An object with no declared shape. Only a value chapter 40 leaves open may
#: use it, through `open_shape`.
OBJECT = {"type": "object"}

#: A money-typed field (spec 40): a scalar in `money.default_currency` or a
#: money object. The editor writes the form the document already uses. The
#: object form is closed: a key a money object does not have is refused, not
#: dropped on the way to the document.
MONEY = {
    "anyOf": [
        {"type": "number"},
        {
            "type": "object",
            "properties": {
                "amount": {"type": "number", "description": "The amount"},
                "currency": {"type": "string", "description": "ISO 4217 alpha-3 code"},
            },
            "required": ["amount", "currency"],
            "additionalProperties": False,
        },
    ],
    "description": "Amount: a number in money.default_currency, or {amount, currency}.",
    "x-shape": "money",
}

#: Text the document may hold as a number (an unquoted `mcc: 5411`): a string,
#: or an integer, so a value read from a draft can be sent back as it is. A
#: form shows a text field and sends a string. The loader judges the value.
TEXT = {
    "anyOf": [{"type": "string"}, {"type": "integer"}],
    "x-shape": "text",
}

#: The `on_reference` argument of every delete operation (spec 97 §Delete).
ON_REFERENCE = {
    "type": "string",
    "enum": ["refuse", "rebind", "remove_dependents", "cascade"],
    "default": "refuse",
    "description": (
        "What to do while references remain: refuse (default, lists them), rebind "
        "(needs rebind_map), remove_dependents, or cascade."
    ),
}


def described(schema: dict[str, Any], description: str, **extra: Any) -> dict[str, Any]:
    """A copy of a schema fragment with a description (and other keys) set."""
    out = copy.deepcopy(schema)
    out["description"] = description
    out.update(extra)
    return out


def text(description: str) -> dict[str, Any]:
    """Text that may arrive as an integer (`TEXT`)."""
    return described(TEXT, description)


def enum(values: Any, description: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {"type": "string", "enum": list(values)}
    if description:
        out["description"] = description
    return out


def array_of(item: dict[str, Any], description: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {"type": "array", "items": copy.deepcopy(item)}
    if description:
        out["description"] = description
    return out


# ------------------------------------------------------------ form annotations
#
# What a generated form reads beside the JSON Schema keywords (spec 97 §Editor
# UI). The same vocabulary is used at every depth of every operation.

#: The kinds of entity an argument may name. `catalog_refs.reference_index`
#: publishes the entries of the draft under the same names.
REF_KINDS = (
    "vendor", "product", "pop", "profile", "calendar", "region",
    "role", "intent", "outgoing_intent", "trigger",
    "fee", "demand", "fee_sequence", "demand_sequence",
    "container", "ledger", "claim", "holder",
    "product_link", "channel_link",
    "posting_rule", "asset_transfer",
)
#: The keys of `x-ref` that scope a reference. Each names an argument of the
#: operation; the picker keeps the entries whose field of that name equals the
#: argument's value.
REF_SCOPES = ("vendor", "product", "profile", "pop", "intent", "holder", "opening_products")
#: The named shapes of `x-shape`.
SHAPES = ("money", "role_selector", "text")

#: `where` of every `custodian_role` picker (ADR-0012 decision 38): the role
#: entries whose selector names a custodian product by `product_id`
#: (`catalog_refs`: `resolves_to_class`). The author may still type another.
CUSTODIAN_ROLE_WHERE = {"resolves_to_class": CUSTODIAN_PRODUCT_CLASS}


def ref(kind: str, description: str = "", *, classes: Any = None, context: bool = False,
        also: Any = None, where: Optional[dict[str, Any]] = None, keys_of: Optional[str] = None,
        of: Optional[str] = None, **scope: str) -> dict[str, Any]:
    """A string argument that names an existing entity of the draft.

    `classes`: the product classes a product reference accepts. `context`: a
    role reference that also takes a `ctx.` context reference. `also`: literal
    contract tokens the argument takes beside the entries. `where`: entry
    fields an offered entry must hold. `keys_of`: a map argument of the same
    operation whose authored keys are offered too. `of`: on the vendor part of
    a product reference, the argument that holds the product. `scope`: scope
    key -> the argument that holds the scoping id (`REF_SCOPES`).
    """
    if kind not in REF_KINDS:
        raise ValueError(f"unknown reference kind '{kind}'")
    unknown = sorted(k for k in scope if k not in REF_SCOPES)
    if unknown:
        raise ValueError(f"unknown reference scope(s) {unknown} for kind '{kind}'")
    mark: dict[str, Any] = {"kind": kind}
    if classes is not None:
        mark["classes"] = list(classes)
    if context:
        mark["context"] = True
    if also is not None:
        mark["also"] = list(also)
    if where:
        mark["where"] = dict(where)
    if keys_of is not None:
        mark["keys_of"] = keys_of
    if of is not None:
        mark["of"] = of
    mark.update(scope)
    out: dict[str, Any] = {"type": "string", "x-ref": mark}
    if description:
        out["description"] = description
    return out


def new_id(kind: str, description: str = "") -> dict[str, Any]:
    """A string argument that is the id of an entity the operation creates.
    It stays a text field; the form may offer an unused id of that kind."""
    if kind not in REF_KINDS:
        raise ValueError(f"unknown entity kind '{kind}'")
    out: dict[str, Any] = {"type": "string", "x-new-id": kind}
    if description:
        out["description"] = description
    return out


def mapping_of(value: dict[str, Any], description: str = "", *, key: Optional[dict[str, Any]] = None,
               fixed: Optional[dict[str, dict[str, Any]]] = None) -> dict[str, Any]:
    """A map whose keys the author names: every value has the shape `value`.
    `key` says what a key is (a schema; it may carry `x-ref`). `fixed` are keys
    the map always shows beside the authored ones."""
    out: dict[str, Any] = {
        "type": "object",
        "propertyNames": copy.deepcopy(key) if key is not None else {"type": "string"},
        "additionalProperties": copy.deepcopy(value),
    }
    if fixed:
        out["properties"] = copy.deepcopy(fixed)
    if description:
        out["description"] = description
    return out


def option(label: str, *keys: str, also: Any = ()) -> dict[str, Any]:
    """One alternative of a choice: the keys given together when it is taken,
    and the keys that may accompany them."""
    out: dict[str, Any] = {"label": label, "keys": list(keys)}
    if also:
        out["with"] = list(also)
    return out


def choice(*options: dict[str, Any], required: bool = False) -> dict[str, Any]:
    """Alternatives among the keys of one object: at most one option is given,
    exactly one when `required`."""
    return {"options": [copy.deepcopy(o) for o in options], "required": bool(required)}


def role_selector(description: str = "", *,
                  product_where: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """One `entity_roles` selector (spec 40 §pipeline_role_bindings): a vendor,
    a product (its vendor may accompany it) or the local sink.

    `product_where`: entry fields a product the picker offers must hold. The
    condition sits on the mark of the `product_id` part."""
    out: dict[str, Any] = {
        "type": "object",
        "properties": {
            "agent_id": ref(
                "vendor", "A vendor_id; alone, or with product_id to name that vendor's product"),
            "product_id": ref("product", "A product_id", where=product_where),
            "local": described(BOOLEAN, "true: the local sink; not combined with agent_id or product_id"),
        },
        "additionalProperties": False,
        "x-shape": "role_selector",
        "x-choice": [choice(
            option("vendor", "agent_id"),
            option("product", "product_id", also=("agent_id",)),
            option("local sink", "local"),
            required=True)],
    }
    if description:
        out["description"] = description
    return out


class _Presence:
    """A condition on whether an argument holds a value at all."""

    def __init__(self, given: bool) -> None:
        self.given = given


#: Condition values of `when` / `required_when` / `any_of`: the named argument
#: holds any non-empty value (published as `true`), or holds none (`false`).
#: `False` and `0` are values; an empty string, list or mapping is not.
GIVEN = _Presence(True)
NOT_GIVEN = _Presence(False)


def _condition(conditions: dict[str, Any]) -> dict[str, Any]:
    """Argument name -> the values it must hold one of (a list), or whether
    it must hold any value (`true` / `false`)."""
    out: dict[str, Any] = {}
    for name, values in conditions.items():
        if isinstance(values, _Presence):
            out[name] = values.given
        else:
            out[name] = list(values) if isinstance(values, (list, tuple)) else [values]
    return out


def when(schema: dict[str, Any], **conditions: Any) -> dict[str, Any]:
    """A copy of `schema` that applies only while each named argument holds
    one of the listed values (argument name -> value or values), or holds any
    value / none (`GIVEN` / `NOT_GIVEN`)."""
    out = copy.deepcopy(schema)
    out["x-when"] = _condition(conditions)
    return out


def required_when(schema: dict[str, Any], **conditions: Any) -> dict[str, Any]:
    """A copy of `schema` marked required though `required` does not list it:
    always (no condition), or while each named argument holds one of the
    listed values (or `GIVEN` / `NOT_GIVEN`). The operation makes the
    refusal, with its own reason."""
    out = copy.deepcopy(schema)
    out["x-required"] = _condition(conditions) if conditions else True
    return out


def any_of(*keys: str, text: str, when: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """One `x-any-of` entry: at least one of `keys` of an object is given.
    `text` says so in words. `when`: only while that condition holds
    (argument name -> value, values, `GIVEN` or `NOT_GIVEN`)."""
    out: dict[str, Any] = {"keys": list(keys), "text": text}
    if when:
        out["when"] = _condition(when)
    return out


def money_fact(schema: dict[str, Any], amount: str, *, condition: Optional[str] = None) -> dict[str, Any]:
    """A copy of `schema` marked as a money fact a kit requires (spec 97
    §Kits). `amount` names the row of spec 97 §Money facts. Without
    `condition` the fact is always required; with it, only in that case."""
    out = copy.deepcopy(schema)
    mark: dict[str, Any] = {"amount": amount, "required": "always" if condition is None else "conditional"}
    if condition is not None:
        mark["condition"] = condition
    out["x-money-fact"] = mark
    return out


def from_document(schema: dict[str, Any], text: str) -> dict[str, Any]:
    """A copy of `schema` for an argument a kit reads from the draft when it
    is omitted. `text` says what is read. When the draft gives several
    answers the kit is refused with `missing_argument` and
    `details.candidates[<argument path>]`, which the form offers."""
    out = copy.deepcopy(schema)
    out["x-from-document"] = text
    return out


def open_shape(description: str) -> dict[str, Any]:
    """An object whose shape chapter 40 leaves open: the one value a form
    edits as raw JSON."""
    return {"type": "object", "description": description, "x-open-shape": True}


# ----------------------------------------------------------------------- spec


Handler = Callable[["OpContext", dict[str, Any]], None]


@dataclass(frozen=True)
class OperationSpec:
    name: str
    group: str
    summary: str
    params: dict[str, dict[str, Any]]
    required: tuple[str, ...]
    #: Required companions: what the same batch (or the document) must also
    #: hold for the result to stand (spec 97 §Session API, ADR-0012 decision 7).
    companions: tuple[str, ...]
    #: Validation codes the operation is written to satisfy (spec 50).
    codes: tuple[str, ...]
    handler: Handler = field(repr=False, compare=False)
    kit: bool = False
    #: For a kit: the party shape it creates, as Inspect names it.
    shape: Optional[str] = None
    #: For a kit: what it authors, in words (spec 97 §Kits table).
    authors: Optional[str] = None
    #: Alternatives among the arguments (`choice`), published as `x-choice`.
    choices: tuple[dict[str, Any], ...] = ()
    #: Groups of arguments of which at least one is given (`any_of`),
    #: published as `x-any-of`.
    any_of: tuple[dict[str, Any], ...] = ()

    def input_schema(self) -> dict[str, Any]:
        schema: dict[str, Any] = {
            "type": "object",
            "properties": copy.deepcopy(self.params),
            "required": list(self.required),
            "additionalProperties": False,
        }
        if self.choices:
            schema["x-choice"] = copy.deepcopy(list(self.choices))
        if self.any_of:
            schema["x-any-of"] = copy.deepcopy(list(self.any_of))
        return schema

    def to_catalog(self) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "name": self.name,
            "group": self.group,
            "summary": self.summary,
            "kit": self.kit,
            "arguments": self.input_schema(),
            "required_companions": list(self.companions),
            "validation_codes": list(self.codes),
        }
        if self.kit:
            entry["shape"] = self.shape
            entry["authors"] = self.authors
        return entry


_REGISTRY: dict[str, OperationSpec] = {}

#: Display order of the groups in the catalog (spec 97 §Operation catalog).
GROUPS = (
    "document",
    "calendars_regions",
    "vendors_products",
    "pops",
    "pipeline",
    "pricing",
    "rename",
    "kits",
)


def operation(
    name: str,
    *,
    group: str,
    summary: str,
    params: Optional[dict[str, dict[str, Any]]] = None,
    required: tuple[str, ...] | list[str] = (),
    companions: tuple[str, ...] | list[str] = (),
    codes: tuple[str, ...] | list[str] = (),
    kit: bool = False,
    shape: Optional[str] = None,
    authors: Optional[str] = None,
    choices: tuple[dict[str, Any], ...] | list[dict[str, Any]] = (),
    any_of: tuple[dict[str, Any], ...] | list[dict[str, Any]] = (),
) -> Callable[[Handler], Handler]:
    """Register `handler` as the operation `name`."""
    if group not in GROUPS:
        raise ValueError(f"unknown operation group '{group}' for '{name}'")
    params = dict(params or {})
    missing = [r for r in required if r not in params]
    if missing:
        raise ValueError(f"operation '{name}' requires undeclared argument(s) {missing}")
    for one in choices:
        stray = sorted({key for opt in one["options"] for key in opt["keys"] + opt.get("with", [])
                        if key not in params})
        if stray:
            raise ValueError(f"operation '{name}' has a choice among undeclared argument(s) {stray}")
    for one in any_of:
        stray = sorted(key for key in one["keys"] if key not in params)
        if stray:
            raise ValueError(f"operation '{name}' asks for one of undeclared argument(s) {stray}")

    def register(handler: Handler) -> Handler:
        if name in _REGISTRY:
            raise ValueError(f"operation '{name}' is registered twice")
        _REGISTRY[name] = OperationSpec(
            name=name, group=group, summary=summary, params=params,
            required=tuple(required), companions=tuple(companions), codes=tuple(codes),
            handler=handler, kit=kit, shape=shape, authors=authors, choices=tuple(choices),
            any_of=tuple(any_of),
        )
        return handler

    return register


def get_spec(name: str) -> Optional[OperationSpec]:
    _load_families()
    return _REGISTRY.get(name)


def all_specs() -> list[OperationSpec]:
    _load_families()
    order = {g: i for i, g in enumerate(GROUPS)}
    return sorted(_REGISTRY.values(), key=lambda s: (order[s.group], s.name))


def catalog() -> list[dict[str, Any]]:
    """The operation catalog: name, arguments, required companions, and the
    validation codes each operation is written to satisfy."""
    return [s.to_catalog() for s in all_specs()]


_FAMILIES_LOADED = False


def _load_families() -> None:
    global _FAMILIES_LOADED
    if _FAMILIES_LOADED:
        return
    _FAMILIES_LOADED = True
    # Imported for their registration side effect.
    from engine.world_builder.editor import operations  # noqa: F401


#: Refusals an operation makes on the arguments as submitted, before they are
#: checked against its declaration: operation name -> `guard(args)`, which
#: raises `OperationError`. It lets an operation answer a value its catalog
#: entry does not offer with a reason of its own (`delete_pop` and `rebind`).
_GUARDS: dict[str, Callable[[dict[str, Any]], None]] = {}


def argument_guard(name: str) -> Callable[[Callable[[dict[str, Any]], None]], Callable[[dict[str, Any]], None]]:
    """Register `guard` to run on the submitted arguments of operation `name`."""

    def register(guard: Callable[[dict[str, Any]], None]) -> Callable[[dict[str, Any]], None]:
        _GUARDS[name] = guard
        return guard

    return register


# ------------------------------------------------------------ argument checks


_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "number": (int, float),
    "integer": (int,),
    "boolean": (bool,),
    "object": (dict,),
    "array": (list,),
    "null": (type(None),),
}


class _Mismatch(str):
    """Why a value does not fit its schema. It reads as the reason text;
    `reason` is the refusal reason `check_arguments` raises with and `details`
    goes into the refusal's details."""

    reason: str
    details: dict[str, Any]

    def __new__(cls, text: str, *, reason: str = "invalid_argument",
                details: Optional[dict[str, Any]] = None) -> "_Mismatch":
        out = super().__new__(cls, text)
        out.reason = reason
        out.details = dict(details or {})
        return out

    def under(self, prefix: str) -> "_Mismatch":
        """The same mismatch, located under a key or an index."""
        return _Mismatch(f"{prefix}: {self}", reason=self.reason, details=self.details)


def _under(prefix: str, reason: str) -> str:
    return reason.under(prefix) if isinstance(reason, _Mismatch) else f"{prefix}: {reason}"


def _matches(schema: dict[str, Any], value: Any) -> Optional[str]:
    """Return None when `value` fits `schema`, else a short reason."""
    if "anyOf" in schema:
        reasons = [_matches(option, value) for option in schema["anyOf"]]
        if any(r is None for r in reasons):
            return None
        text = "matches none of the accepted forms (" + "; ".join(r for r in reasons if r) + ")"
        # A form refused only for a key it does not declare keeps that reason.
        stray = next((r for r in reasons if getattr(r, "reason", None) == "unknown_argument"), None)
        return _Mismatch(text, reason=stray.reason, details=stray.details) if stray is not None else text
    declared = schema.get("type")
    if declared is not None:
        names = declared if isinstance(declared, list) else [declared]
        ok = False
        for type_name in names:
            py = _JSON_TYPES.get(type_name, ())
            if isinstance(value, bool) and type_name in ("number", "integer"):
                continue  # a boolean is not a number here
            if isinstance(value, py):
                ok = True
                break
        if not ok:
            return f"expected {' or '.join(names)}, got {type(value).__name__}"
    if "enum" in schema and value not in schema["enum"]:
        return f"must be one of {schema['enum']}, got {value!r}"
    if isinstance(value, dict):
        for key in schema.get("required", ()):
            if key not in value:
                # Also a key given as `null`: it was dropped as not given.
                return _Mismatch(f"is missing '{key}'", details={"missing": [key]})
        properties = schema.get("properties") or {}
        if schema.get("additionalProperties") is False:
            # An object with a fixed shape: a key it does not declare would be
            # written into the document and ignored by the loader, so the
            # caller is told, as for a misnamed top-level argument.
            unknown = sorted(str(k) for k in value if k not in properties)
            if unknown:
                accepted = sorted(properties)
                return _Mismatch(
                    f"has unknown key(s) {unknown}; it takes {accepted}",
                    reason="unknown_argument", details={"unknown": unknown, "accepted": accepted})
        for key, sub in properties.items():
            if key in value and value[key] is not None:
                reason = _matches(sub, value[key])
                if reason:
                    return _under(key, reason)
        each = schema.get("additionalProperties")
        if isinstance(each, dict):
            # A map whose keys the author names: every value has one shape.
            for key, sub in value.items():
                if key in properties or sub is None:
                    continue
                reason = _matches(each, sub)
                if reason:
                    return _under(str(key), reason)
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(value):
            reason = _matches(schema["items"], item)
            if reason:
                return _under(f"[{i}]", reason)
    return None


#: The largest magnitude a number argument may have. No count, amount, rate,
#: offset or seed of a world comes near it, and beyond it arithmetic on the
#: value overflows (an integer of thousands of digits cannot even be printed).
MAX_NUMBER_MAGNITUDE = 2 ** 63


def _unwritable(value: Any, where: str = "") -> Optional[str]:
    """Why an argument value cannot be written into a draft, else None.

    A number that is not finite (NaN, Infinity, -Infinity), a number whose
    magnitude is above `MAX_NUMBER_MAGNITUDE` and a string that is not valid
    Unicode text (a lone surrogate) have no place in a world: the first cannot
    be carried by JSON, the second cannot be computed with, the third cannot
    be written as YAML. They are refused wherever they sit in the value,
    whatever its schema, before any handler runs.
    """
    if isinstance(value, float) and not math.isfinite(value):
        return f"{where or 'the value'} is not a finite number ({value!r})"
    if isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) > MAX_NUMBER_MAGNITUDE:
        # The size is told in bits: an integer this long may not convert to text.
        size = (f"an integer of {value.bit_length()} bits" if isinstance(value, int) else repr(value))
        return f"{where or 'the value'} is too large to use ({size}); the largest magnitude is 2**63"
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return f"{where or 'the value'} is not valid Unicode text ({value!a})"
        return None
    if isinstance(value, dict):
        for key, sub in value.items():
            reason = _unwritable(key, f"a key of {where}" if where else "a key") or _unwritable(
                sub, f"{where}.{key}" if where else str(key))
            if reason:
                return reason
    elif isinstance(value, (list, tuple)):
        for i, sub in enumerate(value):
            reason = _unwritable(sub, f"{where}[{i}]")
            if reason:
                return reason
    return None


def _without_null_keys(value: Any) -> Any:
    """`value` without the keys of its mappings that hold `null`, at any depth
    and inside lists. A `null` that is an element of a list is not a key and
    stays, for the schema to judge."""
    if isinstance(value, dict):
        return {key: _without_null_keys(sub) for key, sub in value.items() if sub is not None}
    if isinstance(value, list):
        return [_without_null_keys(sub) for sub in value]
    return value


def check_arguments(spec: OperationSpec, args: Any) -> dict[str, Any]:
    """Check a submitted argument mapping against the operation's declaration.

    Unknown arguments are refused, so a caller that misnames a field is told
    instead of having the value silently dropped; the same holds inside a
    nested object whose schema says `"additionalProperties": False`. A value
    that holds a non-finite number, a number of a magnitude above 2**63 or a
    string that is not Unicode text is refused wherever it sits.

    A `null` value means "not given", for every operation and at every depth.
    A top-level `null` reads as an optional argument that was not passed. A
    key of a nested object argument that holds `null` (also in an object
    inside a list) is dropped before the value is checked and before the
    handler sees it, so no handler writes a `null` field into the draft and a
    required key given as `null` is reported as missing. No operation gives a
    nested `null` another meaning.
    """
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise OperationError(
            "invalid_argument", f"{spec.name}: arguments must be a mapping, got {type(args).__name__}")
    args = {key: _without_null_keys(value) for key, value in args.items()}
    guard = _GUARDS.get(spec.name)
    if guard is not None:
        guard(args)
    unknown = sorted(k for k in args if k not in spec.params)
    if unknown:
        raise OperationError(
            "unknown_argument",
            f"{spec.name}: unknown argument(s) {unknown}; it takes {sorted(spec.params)}",
            details={"unknown": unknown, "accepted": sorted(spec.params)},
        )
    missing = [k for k in spec.required if args.get(k) is None]
    if missing:
        raise OperationError(
            "missing_argument",
            f"{spec.name}: missing required argument(s) {missing}",
            details={"missing": missing},
        )
    for key, value in args.items():
        if value is None:
            continue
        unwritable = _unwritable(value)
        if unwritable:
            raise OperationError(
                "invalid_argument", f"{spec.name}: argument '{key}': {unwritable}",
                details={"argument": key},
            )
        reason = _matches(spec.params[key], value)
        if reason:
            raise OperationError(
                getattr(reason, "reason", "invalid_argument"),
                f"{spec.name}: argument '{key}' {reason}",
                details={"argument": key, **getattr(reason, "details", {})},
            )
    return dict(args)


# -------------------------------------------------------------------- renames


#: The kind whose id scopes the ids of a kind: a product is addressed inside
#: its vendor, an entity of a profile inside that profile. A kind that is not
#: here is addressed by its id alone.
PARENT_KIND: dict[str, str] = {
    "product": "vendor",
    "intent": "profile",
    "ledger": "profile",
    "container": "profile",
    "fee": "profile",
    "demand": "profile",
    "fee_sequence": "profile",
    "demand_sequence": "profile",
}


@dataclass(frozen=True)
class Rename:
    """One id a rename operation of the batch changed."""

    kind: str
    old: Any
    new: Any
    #: The id of the vendor (for a product) or of the profile (for an entity
    #: of a profile) that held the entity when it was renamed, else None.
    parent_id: Any = None


class FinalIds:
    """Which id an entity has at the end of the batch.

    An operation knows an entity by the id it had when the operation ran. A
    later operation of the same batch may rename it, and rename it again. The
    resolver follows the renames the batch recorded after one moment (`since`,
    a position in the rename log), in order, so a chain `a -> b -> c` gives
    `c`. A rename recorded before that moment is about an earlier entity and
    is not followed. An id nothing renamed comes back unchanged, so an entity
    that was deleted keeps its last id and a lookup by it finds nothing.
    """

    def __init__(self, renames: Sequence[Rename], since: int) -> None:
        self._renames = renames
        self._since = since

    def pair(self, kind: str, entity_id: Any, parent_id: Any = None) -> tuple[Any, Any]:
        """`(parent id, id)` of an entity at the end of the batch. `parent_id`
        is the vendor of a product or the profile of an entity of a profile,
        as the operation knew it; None follows the id whatever its parent."""
        parent_kind = PARENT_KIND.get(kind)
        for rename in self._renames[self._since:]:
            if (rename.kind == kind and rename.old == entity_id
                    and (parent_id is None or rename.parent_id is None or rename.parent_id == parent_id)):
                entity_id = rename.new
            elif parent_id is not None and rename.kind == parent_kind and rename.old == parent_id:
                parent_id = rename.new
        return parent_id, entity_id

    def of(self, kind: Any, entity_id: Any, parent_id: Any = None) -> Any:
        """The id at the end of the batch. `kind` may be several kinds, for an
        id that names an entity of one of them (the `holder_id` of a claim is
        a Pop or a product): the renames of each are followed."""
        if isinstance(kind, str):
            return self.pair(kind, entity_id, parent_id)[1]
        for rename in self._renames[self._since:]:
            if rename.kind in kind and rename.old == entity_id:
                entity_id = rename.new
        return entity_id

    def product(self, product_id: Any, vendor_id: Any = None) -> tuple[Any, Any]:
        """`(vendor_id, product_id)` of a product at the end of the batch."""
        return self.pair("product", product_id, vendor_id)

    def ref(self, selector: Any) -> Any:
        """A `{vendor_id, product_id}` mapping with the ids of the end of the
        batch (a copy; another value comes back as it is)."""
        if not isinstance(selector, dict):
            return selector
        vendor_id, product_id = self.product(selector.get("product_id"), selector.get("vendor_id"))
        out = dict(selector)
        if "vendor_id" in out:
            out["vendor_id"] = vendor_id
        if "product_id" in out:
            out["product_id"] = product_id
        return out


#: The rename record of a batch that renamed nothing: every id comes back as
#: it is.
NO_RENAMES = FinalIds((), 0)


# -------------------------------------------------------------------- context


@dataclass
class _OpeningRow:
    """One opening row of the document a batch named (`OpContext.opening_fact`)."""

    #: The row mapping of the working document. Held so that it stays the
    #: object the key was taken from.
    row: Any
    #: The one money fact that names the row.
    fact: dict[str, Any]
    #: The caller of `apply` said which amount it is.
    named_by_caller: bool


class OpContext:
    """What a handler works with while one batch is applied to a copy."""

    def __init__(self, doc: dict[str, Any], batch: list[dict[str, Any]]) -> None:
        #: The working copy of the parsed document. Handlers mutate it in place.
        self.doc = doc
        #: The submitted batch, as given (read-only for handlers).
        self.batch = batch
        #: Index in `batch` of the operation being applied.
        self.index = 0
        #: Every primitive applied, in order: {"op", "args", "from_kit"}.
        self.expanded: list[dict[str, Any]] = []
        #: Money facts named by kits and money-writing operations (spec 97
        #: §Money facts the editor must be able to name).
        self.money_facts: list[dict[str, Any]] = []
        #: Free notes for the preview (suggested defaults used, and the like).
        self.notes: list[dict[str, Any]] = []
        #: Entities and rows a delete removes: {"kind", "id", "path", "why"}.
        self.removed: list[dict[str, Any]] = []
        #: References a delete rebinds: {"path", "from", "to"}.
        self.rebound: list[dict[str, Any]] = []
        #: What operations of the batch keep for the ones that follow, each
        #: under a key of its own.
        self.kept: dict[Any, Any] = {}
        self._deferred: list[tuple[str, int, Optional[str], int, Callable[[dict[str, Any]], None]]] = []
        self._kit_stack: list[str] = []
        self._current_op: Optional[str] = None
        #: Every id a rename operation of the batch changed, in order.
        self._renames: list[Rename] = []
        #: Position in `_renames` when each entry of `expanded` was applied.
        self._expanded_marks: list[int] = []
        #: Position in `_renames` the running deferred check was deferred at.
        self._since: Optional[int] = None
        #: Money facts to name again after the batch: (fact, render, position).
        self._rendered: list[tuple[dict[str, Any], Callable[[FinalIds], dict[str, Any]], int]] = []
        #: What each running `apply` said about the money fact of its operation.
        self._fact_names: list[Any] = []
        #: The opening rows named so far: (id of the row mapping, part) -> row.
        self._opening_rows: dict[tuple[int, str], _OpeningRow] = {}

    # -- kits -----------------------------------------------------------------

    def apply(self, name: str, args: dict[str, Any], *, money_fact: Any = None) -> None:
        """Apply one operation from inside a kit (or a composite operation).

        `money_fact`: what the caller knows about the amount the operation
        opens, when the operation names one (`set_container_opening`,
        `set_deposit_opening`): a mapping of `money_fact` keys, for one
        `amount` the row of spec 97 §Money facts the opening is, or
        `render(ids)` returning that mapping with every id asked from `ids`.
        The operation still names the amount once (`opening_fact`); these
        keys replace its own. It holds for this operation only, not for
        those it applies."""
        self._fact_names.append(money_fact)
        try:
            _dispatch(self, name, args)
        finally:
            self._fact_names.pop()

    @property
    def fact_named_by_caller(self) -> Any:
        """What the caller of `apply` said about the money fact of the
        operation that is running, else None."""
        return self._fact_names[-1] if self._fact_names else None

    @property
    def in_kit(self) -> Optional[str]:
        return self._kit_stack[-1] if self._kit_stack else None

    # -- post-batch checks ----------------------------------------------------

    def defer(self, check: Callable[[dict[str, Any]], None]) -> None:
        """Run `check(doc)` after every operation of the batch has been applied.

        Use it for a required companion that another operation of the same
        batch may supply (spec 97: `bind_pop_custodian` and its opening row,
        `delete_product` and the vendor's last product, need shares that must
        sum to 1 after the batch). `check` raises `OperationError`.
        """
        self._deferred.append(
            (self._current_op or "?", self.index, self.in_kit, len(self._renames), check))

    # -- ids renamed in the batch ---------------------------------------------

    def renamed(self, kind: str, old: Any, new: Any, *, parent_id: Any = None) -> None:
        """Record that a rename operation changed the id of an entity. A copy
        (a clone) is another entity and is not recorded."""
        self._renames.append(Rename(kind, old, new, parent_id))

    @property
    def renames(self) -> FinalIds:
        """The rename record of the whole batch: asked with an id of the
        document the batch started on, it gives the id at the end of the
        batch. A batch that renamed nothing gives every id back as it is."""
        return FinalIds(self._renames, 0)

    @property
    def ids(self) -> FinalIds:
        """The ids of the end of the batch, for the code that is running. A
        deferred check asks it for the id an entity has now, given the id it
        had when the check was deferred: every lookup of a deferred check by
        an id captured earlier goes through it. Inside a handler nothing has
        been renamed since, and every id comes back as it is."""
        return FinalIds(self._renames, len(self._renames) if self._since is None else self._since)

    def applied(self) -> list[tuple[dict[str, Any], FinalIds]]:
        """Every primitive of `expanded` with the resolver of its moment: the
        ids in its arguments are those of the time it ran."""
        return [(entry, FinalIds(self._renames, mark))
                for entry, mark in zip(self.expanded, self._expanded_marks)]

    # -- preview annotations --------------------------------------------------

    def note(self, kind: str, message: str, **data: Any) -> None:
        """One note of the preview. Every note carries `kind`, `message`,
        `operation` (the operation that wrote it; for a note written from a
        check deferred to the end of the batch, the operation that deferred
        it) and `from_kit` (the kit that operation ran in, else None). `data`
        adds keys of the note's own (spec 97 §Companion fixes, spec 101)."""
        entry = {"kind": kind, "message": message, "operation": self._current_op,
                 "from_kit": self.in_kit}
        # A caller that names the operation itself names one; it cannot
        # leave a note without its operation.
        entry.update((key, value) for key, value in data.items()
                     if not (key == "operation" and value is None))
        self.notes.append(entry)

    def money_fact(
        self,
        *,
        amount: str,
        profile_and_field: str,
        holder: str,
        opening_amount: Any,
        payment_source: str,
        runtime_resolution: str,
        **extra: Any,
    ) -> dict[str, Any]:
        """Name one amount the batch writes (spec 97 §Kits: profile and field,
        holder, opening amount, payment source, runtime resolution).

        The text is kept as given. A fact that names an entity by an id a
        later operation of the batch may change is named with
        `money_fact_by`, unless it is named from a deferred check, which
        already reads the document the batch leaves."""
        fact = self._fact(
            amount=amount, profile_and_field=profile_and_field, holder=holder,
            opening_amount=opening_amount, payment_source=payment_source,
            runtime_resolution=runtime_resolution, **extra)
        self.money_facts.append(fact)
        return fact

    def _fact(
        self,
        *,
        amount: str,
        profile_and_field: str,
        holder: str,
        opening_amount: Any,
        payment_source: str,
        runtime_resolution: str,
        **extra: Any,
    ) -> dict[str, Any]:
        """One money fact, not yet in `money_facts`."""
        return {
            "amount": amount,
            "profile_and_field": profile_and_field,
            "holder": holder,
            "opening_amount": opening_amount,
            "payment_source": payment_source,
            "runtime_resolution": runtime_resolution,
            "operation": self._current_op,
            "from_kit": self.in_kit,
            **extra,
        }

    def money_fact_by(self, render: Callable[[FinalIds], dict[str, Any]]) -> dict[str, Any]:
        """Name one amount whose text names entities by id.

        `render(ids)` returns the arguments of `money_fact`; every id it
        writes into them is asked from `ids`, given the id the operation
        knows. It is called now, and once more after the last operation of
        the batch when a later operation renamed something, so the fact names
        every entity by the id it has at the end of the batch. Amounts and
        other values are those the operation captured: `render` does not read
        the document."""
        fact = self.money_fact(**render(self.ids))
        self._rendered.append((fact, render, len(self._renames)))
        return fact

    def opening_fact(self, row: Any, part: str, named: Any, **fact: Any) -> dict[str, Any]:
        """Name the amount of one opening row of the document, once per batch.

        `row` is the row mapping of the working document (an entry of
        `value_container_balances` or of `deposit_opening_balances`); `part`
        tells apart the amounts one row is named as (a claim row that is both
        the settlement claim and the fee claim of its holder). `fact` are the
        arguments of `money_fact`, with `operation` and `from_kit` of the
        operation that wrote the row. `named` is what the caller of `apply`
        said about the amount (`fact_named_by_caller`, read when the
        operation ran): its keys replace the operation's.

        The row is named from a check deferred to the end of the batch, so
        every operation that wrote it names the amount the batch leaves. The
        first to do so gives the fact. Each later one is listed in the fact's
        `also_written_by` as `{operation, from_kit}`, in the order the
        operations ran. A fact named by a caller of `apply` stands in place
        of one no caller named, which is then listed the same way. The amount
        and the currency a caller named give way to those the row holds when
        a later operation of the batch wrote others (`_left_by_the_batch`)."""
        if callable(named):
            named = named(self.ids)
        told = self._fact(**{**fact, **(named or {})})
        if named:
            told["opening_amount"] = _left_by_the_batch(fact.get("opening_amount"), told["opening_amount"])
        key = (id(row), part)
        known = self._opening_rows.get(key)
        if known is None:
            self.money_facts.append(told)
            self._opening_rows[key] = _OpeningRow(row, told, bool(named))
            return told
        kept = known.fact
        if named and not known.named_by_caller:
            writers = [_writer(kept), *kept.get("also_written_by", [])]
            kept.clear()
            kept.update(told)
            known.named_by_caller = True
        else:
            writers = [*kept.get("also_written_by", []), _writer(told)]
        kept["also_written_by"] = writers
        return kept

    def _name_facts_by_final_ids(self) -> None:
        for fact, render, mark in self._rendered:
            if mark == len(self._renames):
                continue  # nothing was renamed after the fact was named
            fact.update(render(FinalIds(self._renames, mark)))

    def will_remove(self, kind: str, entity_id: str, path: str, why: str) -> None:
        self.removed.append({"kind": kind, "id": entity_id, "path": path, "why": why,
                             "operation": self._current_op})

    def will_rebind(self, path: str, old: Any, new: Any) -> None:
        self.rebound.append({"path": path, "from": old, "to": new, "operation": self._current_op})


def _left_by_the_batch(read: Any, said: Any) -> Any:
    """The opening a caller of `apply` named, holding the amount and the
    currency the row has at the end of the batch.

    `read` is the opening the operation read from the row (at the end of
    the batch), `said` the one its caller named when the operation ran. They
    differ when a later operation of the batch wrote the row again, with
    another amount, another currency or both. The fact then names the
    opening the batch leaves, and no longer says which argument gave it
    (`given_as`). A row that holds no currency leaves the one the caller
    named."""
    if not isinstance(read, dict) or not isinstance(said, dict):
        return said
    left = read.get("amount")
    if isinstance(left, bool) or not isinstance(left, (int, float)):
        return said
    currency = read.get("currency")
    same_currency = currency is None or currency == said.get("currency")
    if left == said.get("amount") and same_currency:
        return said
    kept = {key: value for key, value in said.items() if key != "given_as"}
    kept["amount"] = left
    if not same_currency:
        kept["currency"] = currency
    return kept


def _writer(fact: dict[str, Any]) -> dict[str, Any]:
    """The operation a money fact was named for, as `also_written_by` lists it."""
    return {"operation": fact.get("operation"), "from_kit": fact.get("from_kit")}


def _dispatch(ctx: OpContext, name: Any, args: Any) -> None:
    if not isinstance(name, str) or not name:
        raise OperationError("invalid_operation", "an operation needs a name ('op')")
    spec = get_spec(name)
    if spec is None:
        raise OperationError(
            "unknown_operation", f"'{name}' is not an operation of the catalog",
            details={"operation": name},
        )
    checked = check_arguments(spec, args)
    previous = ctx._current_op
    ctx._current_op = name
    if spec.kit:
        ctx._kit_stack.append(name)
    else:
        ctx.expanded.append({"op": name, "args": copy.deepcopy(checked), "from_kit": ctx.in_kit})
        ctx._expanded_marks.append(len(ctx._renames))
    try:
        spec.handler(ctx, checked)
    except OperationError as exc:
        if exc.from_kit is None:
            exc.from_kit = ctx.in_kit if not spec.kit else (
                ctx._kit_stack[-2] if len(ctx._kit_stack) > 1 else None)
        if exc.operation is None:
            exc.operation = name
        raise
    finally:
        if spec.kit:
            ctx._kit_stack.pop()
        ctx._current_op = previous


def run_batch(doc: dict[str, Any], operations: Any) -> OpContext:
    """Apply `operations` to a deep copy of `doc`. Atomic: the first operation
    that cannot be applied raises `OperationError` and nothing is kept.

    `operations` is a list of `{"op": <name>, "args": {...}}`.
    Returns the context; `ctx.doc` is the proposed document.
    """
    if not isinstance(operations, list) or not operations:
        raise OperationError("empty_batch", "a batch is a non-empty list of operations")
    ctx = OpContext(copy.deepcopy(doc), operations)
    try:
        _apply_operations(ctx, operations)
        _run_deferred(ctx)
    except OperationError as exc:
        other = _judge_paths_in_batch(doc, operations, exc)
        if other is not None:
            raise other from None
        raise
    return ctx


def _apply_operations(ctx: OpContext, operations: list[Any], left_out: Any = ()) -> None:
    """Apply each operation in order, but those at the indexes `left_out`."""
    for index, entry in enumerate(operations):
        if index in left_out:
            continue
        ctx.index = index
        try:
            if not isinstance(entry, dict):
                raise OperationError(
                    "invalid_operation", "each operation is a mapping {op, args}")
            extra = sorted(k for k in entry if k not in ("op", "args"))
            if extra:
                raise OperationError(
                    "invalid_operation",
                    f"an operation is {{op, args}}; unexpected key(s) {extra}")
            _dispatch(ctx, entry.get("op"), entry.get("args"))
        except OperationError as exc:
            exc.index = index
            if exc.operation is None:
                exc.operation = entry.get("op") if isinstance(entry, dict) else None
            raise
    ctx._name_facts_by_final_ids()


def _run_deferred(ctx: OpContext, passed_over: Optional[Callable[[OperationError], bool]] = None) -> None:
    """Run the checks the operations deferred to the end of the batch. A
    refusal `passed_over` accepts is dropped and the next check runs."""
    for op_name, index, kit, since, check in ctx._deferred:
        ctx._since = since
        # The check runs as the operation that deferred it, in the kit that
        # operation ran in: what it notes names that operation.
        ctx._current_op = op_name
        ctx._kit_stack = [kit] if kit is not None else []
        try:
            check(ctx.doc)
        except OperationError as exc:
            exc.index = index
            exc.operation = exc.operation or op_name
            exc.from_kit = exc.from_kit or kit
            if passed_over is None or not passed_over(exc):
                raise
        finally:
            ctx._since = None
            ctx._current_op = None
            ctx._kit_stack = []


# ------------------------------------------------- the paths of a refusal
#
# A refusal that asks the author to choose a path names the paths that can be
# used (`details.choices`, `cancel` first) and, for each path that cannot,
# the reason (`details.unavailable`). The operation judges them on the
# document as it stands when the operation runs. Other operations of the
# batch may change the answer (a later one adds the product that lets a
# vendor stand, or fails once a cascade has removed what it addresses), so
# with more than one operation each path is tried in the batch.


def _asks_for_a_path(exc: OperationError) -> bool:
    return isinstance(exc.details.get("choices"), list) and isinstance(exc.details.get("unavailable"), dict)


def _try_path(doc: dict[str, Any], operations: list[Any], index: int, path: str) -> PathTrial:
    """The batch on a copy of `doc`, with `on_reference` = `path` on the
    operation at `index`.

    Another operation that asks a path question of its own is left out of the
    trial: its question stays open and is asked once this one is settled. So
    is such a question among the deferred checks. A trial starts no trial.
    """
    entry = dict(operations[index])
    args = dict(entry.get("args") or {})
    args.pop("rebind_map", None)
    args["on_reference"] = path
    entry["args"] = args
    trial = list(operations)
    trial[index] = entry
    left_out: set[int] = set()

    def open_question(exc: OperationError) -> bool:
        return exc.index != index and _asks_for_a_path(exc)

    while True:
        ctx = OpContext(copy.deepcopy(doc), trial)
        try:
            _apply_operations(ctx, trial, left_out)
        except OperationError as exc:
            if open_question(exc) and exc.index not in left_out:
                left_out.add(exc.index)
                continue
            return PathTrial(path, exc, refused_here=exc.index == index)
        try:
            _run_deferred(ctx, passed_over=open_question)
        except OperationError as exc:
            return PathTrial(path, exc, refused_here=exc.index == index)
        return PathTrial(path, None)


def _judge_paths_in_batch(doc: dict[str, Any], operations: list[Any],
                          exc: OperationError) -> Optional[OperationError]:
    """Make the paths of a refused operation true for its batch.

    Applies to a batch of more than one operation, when the refusal of a
    submitted operation asks for a path. Every path but `rebind` (which
    cannot be tried without a map and keeps the operation's judgment) is
    tried in the batch. A path whose trial stands is usable. A path whose
    trial is refused is not: by the operation itself, it keeps the reason
    the operation gave (or takes the trial's); by another operation, the
    reason says where the batch is refused and why. `details.choices` and
    `details.unavailable` are rewritten, then the operation restates the
    refusal (`OperationError.in_batch`). Returns a refusal to raise instead,
    when the operation gives one.
    """
    if len(operations) < 2 or not _asks_for_a_path(exc) or exc.from_kit is not None:
        return None
    index = exc.index
    entry = operations[index] if isinstance(index, int) and 0 <= index < len(operations) else None
    if not isinstance(entry, dict) or entry.get("op") != exc.operation:
        return None
    spec = get_spec(exc.operation) if isinstance(exc.operation, str) else None
    offered = (spec.params.get("on_reference") or {}).get("enum") if spec is not None else None
    if not isinstance(offered, list):
        return None
    choices, unavailable = exc.details["choices"], exc.details["unavailable"]
    named = [p for p in choices if p != "cancel"] + [p for p in unavailable if p not in choices]
    order = [p for p in offered if p in named] + [p for p in named if p not in offered]
    trials = {path: _try_path(doc, operations, index, path)
              for path in order if path in offered and path not in ("refuse", "rebind")}
    if not trials:
        return None
    usable: list[str] = []
    reasons: dict[str, str] = {}
    for path in order:
        trial = trials.get(path)
        if trial is None:
            if path in unavailable:
                reasons[path] = unavailable[path]
            else:
                usable.append(path)
        elif trial.usable:
            usable.append(path)
        elif trial.refused_here and path in unavailable:
            reasons[path] = unavailable[path]
        else:
            reasons[path] = trial.reason
    exc.details["choices"] = ["cancel"] + usable
    exc.details["unavailable"] = reasons
    if exc.in_batch is None:
        return None
    other = exc.in_batch(trials)
    if other is not None:
        other.index = exc.index
        other.operation = other.operation or exc.operation
    return other
