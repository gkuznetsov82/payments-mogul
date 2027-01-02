"""Routes from channels to instruments, read from a draft document (spec 97
§Fitting kits to existing routes).

A draft may be invalid or half-built, so nothing here uses the validated
config: the walk reads the parsed YAML mapping and passes over whatever is not
the shape it expects. It resolves a destination the way the loader's static
route walk does (spec 50 §Static route walk, `engine.config.loader`): a bound
role through the product's `entity_roles`, `ctx.instrument`,
`ctx.instrument.<role>` through the instrument's `entity_roles`,
`ctx.upstream`, `ctx.origin`; an incoming intent is matched by its exact
`intent_id`, and each destination leg hands its `outgoing_intent_id` on.

Terms (spec 97):

- an *instrument* is a product with a `balance_container_ref`;
- a *route* is the path one channel message takes from a channel to an
  instrument whose class the channel accepts; links are not needed;
- a *money-moving* message is `Spend` / `Return` on a `single_message`
  channel and `Spend-Clearing` / `Return-Clearing` on a `dual_message` one;
- the *purchase ids* of an issuer profile are the triggers of its postings
  that debit `customer_funds`, its *refund ids* those of its postings that
  credit it; the other ledger of the posting may be any ledger (ADR-0012
  decision 32). Roots, channel message ids, fee ids and settlement demand
  ids of any profile are left out, and so is the trigger of a posting whose
  `amount_basis` is `fee_amount`, which the run posts for a fee only. An id the profile forwards is a purchase
  id or a refund id when the id it is forwarded as is one: the run time
  hands a product the ids it forwards a message as, beside the id the
  message arrived under, as triggers of its stages
  (`PipelineExecutor._commit_path`).

A fee or a settlement demand on a route may read a role through
`ctx.instrument.<role>`, as a destination leg may (decision 35). The walk
records both: `Walk.instrument_roles` for the legs, `Walk.contract_roles`
for the contracts, and `Walk.unbound_instrument_roles` for those of either
kind the instrument does not bind.

`World` is the index the kits read candidates from, and the pickers of the
kits' ids what they offer (`posting_direction`, `money_moving_deliveries`,
published by `catalog_refs`). `route_mismatches(before, after)` is what a
preview reports after a batch. No function here raises on a
malformed draft, and none changes the document.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from engine.config.models import (
    CHANNEL_MESSAGE_IDS,
    CONTEXT_REF_PREFIX,
    POP_ROOT_INTENT_IDS,
    RESERVED_INTENT_IDS,
    SINK_PRODUCT_CLASSES,
)
from engine.pipeline.postings import CUSTOMER_FUNDS_LEDGER_REF
from engine.pipeline.role_resolver import CTX_INSTRUMENT, CTX_ORIGIN, CTX_UPSTREAM

Key = tuple[str, str]  # (vendor_id, product_id)
#: One destination leg, as a profile authors it: (pipeline_profile_id,
#: incoming intent id, destination role, outgoing intent id).
Delivery = tuple[Optional[str], str, Optional[str], str]

PURCHASE, REFUND = "purchase", "refund"
DIRECTIONS = (PURCHASE, REFUND)
#: The `amount_basis` a posting rule reads the amount of a fee with: the run
#: posts such a rule only when its trigger is a fee that accrued
#: (`PipelineExecutor._amount_for_trigger`).
FEE_AMOUNT_BASIS = "fee_amount"

_SPEND_ROOT, _RETURN_ROOT = POP_ROOT_INTENT_IDS
_CHANNEL_CLASS = SINK_PRODUCT_CLASSES[1]
_DUAL_MESSAGE = "dual_message"
_RUNTIME_SCHEMA = "v3_runtime"
_ROLE_NAME = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
# Spec 40 §transaction_intents: the loader default of a destination leg.
_SYNCHRONOUS = "synchronous"
# The fields of a fee and of a settlement demand that name a party by a role
# or a context reference (spec 40 §fee_sequences, §settlement_demand_sequences).
_FEE_ROLE_FIELDS = ("beneficiary_role", "beneficiary_product_role", "payer_role")
_DEMAND_ROLE_FIELDS = ("creditor_role", "debtor_role")

CONSEQUENCES = {
    PURCHASE: "the purchase does not lower the balance",
    REFUND: "the refund does not raise the balance",
}

# A walk that visits more products than this is given up as not followed: a
# draft may branch without end, and a preview must still answer.
_VISIT_BUDGET = 20000


# ------------------------------------------------------------------- messages


@dataclass(frozen=True)
class Message:
    """One message a channel turns a root into (spec 33 §Channel messages)."""

    message_id: str
    direction: str       # purchase | refund
    money_moving: bool   # False: an authorization

    @property
    def kind(self) -> tuple[str, bool]:
        return (self.direction, self.money_moving)


def messages_of(message_pattern: Any) -> list[Message]:
    """The messages of a channel of that pattern, Spend first, then Return."""
    out: list[Message] = []
    for root, direction in ((_SPEND_ROOT, PURCHASE), (_RETURN_ROOT, REFUND)):
        if message_pattern == _DUAL_MESSAGE:
            out.append(Message(f"{root}-Authorization", direction, False))
            out.append(Message(f"{root}-Clearing", direction, True))
        else:
            out.append(Message(root, direction, True))
    assert all(m.message_id in CHANNEL_MESSAGE_IDS + POP_ROOT_INTENT_IDS for m in out)
    return out


# ---------------------------------------------------------------- safe readers


def _text(value: Any) -> Optional[str]:
    """A non-empty string, else None: an id of another type names nothing."""
    return value if isinstance(value, str) and value else None


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def entity_roles_of(product: Any) -> dict[str, Any]:
    """`pipeline_role_bindings.entity_roles` of a product, `{}` when absent."""
    return _mapping(_mapping(_mapping(product).get("pipeline_role_bindings")).get("entity_roles"))


def selector_key(selector: Any) -> Optional[tuple[Any, Any, bool]]:
    """A role selector as a comparable value, None when it selects nothing."""
    if not isinstance(selector, dict):
        return None
    agent_id, product_id = _text(selector.get("agent_id")), _text(selector.get("product_id"))
    local = selector.get("local") is True
    if not (agent_id or product_id or local):
        return None
    return (agent_id, product_id, local)


def instrument_role_name(ref: Any) -> Optional[str]:
    """`<role>` of a `ctx.instrument.<role>` reference, else None."""
    prefix = CTX_INSTRUMENT + "."
    if isinstance(ref, str) and ref.startswith(prefix) and _ROLE_NAME.match(ref[len(prefix):]):
        return ref[len(prefix):]
    return None


# ----------------------------------------------------------------------- walk


@dataclass
class Walk:
    """What following one intent from one product found."""

    #: The ids under which the instrument was reached, in the order found.
    arriving_ids: list[str] = field(default_factory=list)
    #: For every product visited: the ids it was visited under.
    arrivals: dict[Key, list[str]] = field(default_factory=dict)
    #: The roles read through `ctx.instrument.<role>` on a destination leg.
    instrument_roles: list[str] = field(default_factory=list)
    #: The roles a fee or a settlement demand the message triggers on its
    #: way reads through `ctx.instrument.<role>` (ADR-0012 decision 35).
    contract_roles: list[str] = field(default_factory=list)
    #: Of the roles of both lists, those the instrument does not bind.
    unbound_instrument_roles: list[str] = field(default_factory=list)
    #: For every role of both lists: what reads it, in words.
    role_readers: dict[str, list[str]] = field(default_factory=dict)
    #: Every leg taken: (vendor, product, incoming id, destination role,
    #: outgoing id, target vendor, target product). The path of the route.
    legs: list[tuple[Any, ...]] = field(default_factory=list)
    #: False when a leg could not be resolved, a cycle was met or the walk
    #: was given up: the loader reports such a route.
    followed: bool = True

    @property
    def reached(self) -> bool:
        return bool(self.arriving_ids)


@dataclass(frozen=True)
class Route:
    """One channel message on its way to one instrument the channel accepts."""

    channel: Key
    instrument: Key
    message: Message
    walk: Walk


class World:
    """The products and profiles of a draft, as the route walk needs them."""

    def __init__(self, doc: Any) -> None:
        self.products: dict[Key, dict[str, Any]] = {}
        self.owners: dict[str, list[str]] = {}
        self.profiles: dict[str, dict[str, Any]] = {}
        doc = _mapping(doc)
        pipeline = _mapping(doc.get("pipeline"))
        # Spec 33 §Chained routing: forwarding needs an executable pipeline.
        self.executable = pipeline.get("pipeline_schema_version") == _RUNTIME_SCHEMA
        for profile in _dicts(pipeline.get("pipeline_profiles")):
            profile_id = _text(profile.get("pipeline_profile_id"))
            if profile_id is not None and profile_id not in self.profiles:
                self.profiles[profile_id] = profile
        for vendor in _dicts(_mapping(doc.get("world")).get("vendor_agents")):
            vendor_id = _text(vendor.get("vendor_id"))
            if vendor_id is None:
                continue
            for product in _dicts(vendor.get("products")):
                self.add_product(vendor_id, product)
        self._contract_ids: Optional[set[str]] = None

    def add_product(self, vendor_id: str, product: dict[str, Any]) -> Optional[Key]:
        """Index a product. A kit adds the party it is about to create this
        way, to follow routes to it before it is written."""
        product_id = _text(_mapping(product).get("product_id"))
        if product_id is None or (vendor_id, product_id) in self.products:
            return None
        self.products[(vendor_id, product_id)] = product
        self.owners.setdefault(product_id, []).append(vendor_id)
        return (vendor_id, product_id)

    # -- parties ---------------------------------------------------------------

    def key_of(self, product_id: Any, vendor_id: Any = None) -> Optional[Key]:
        """The key of a product named by id, with or without its vendor."""
        product_id, vendor_id = _text(product_id), _text(vendor_id)
        if product_id is None:
            return None
        if vendor_id is None:
            owners = self.owners.get(product_id, [])
            vendor_id = owners[0] if len(owners) == 1 else None
        key = (vendor_id, product_id)
        return key if vendor_id is not None and key in self.products else None  # type: ignore[return-value]

    def instruments(self) -> list[Key]:
        """Products with a `balance_container_ref` (spec 97)."""
        return [key for key, product in self.products.items()
                if _text(product.get("balance_container_ref")) is not None]

    def channels(self) -> list[Key]:
        return [key for key, product in self.products.items()
                if product.get("product_class") == _CHANNEL_CLASS]

    def accepted_classes(self, channel: Key) -> list[str]:
        accepted = self.products.get(channel, {}).get("accepted_instrument_classes")
        return [c for c in accepted if isinstance(c, str)] if isinstance(accepted, list) else []

    def instruments_of_classes(self, classes: Iterable[Any]) -> list[Key]:
        """The instruments whose class is one of `classes`."""
        wanted = {c for c in classes if isinstance(c, str)}
        return [key for key in self.instruments()
                if _text(self.products[key].get("product_class")) in wanted]

    def accepted_instruments(self, channel: Key) -> list[Key]:
        return self.instruments_of_classes(self.accepted_classes(channel))

    def channels_accepting(self, product_class: Any) -> list[Key]:
        return [key for key in self.channels() if product_class in self.accepted_classes(key)]

    def messages(self, channel: Key) -> list[Message]:
        return messages_of(self.products.get(channel, {}).get("message_pattern"))

    def profile_of(self, key: Key) -> Optional[dict[str, Any]]:
        profile_id = _text(self.products.get(key, {}).get("pipeline_profile_id"))
        return self.profiles.get(profile_id) if profile_id is not None else None

    # -- posted ids ------------------------------------------------------------

    def contract_ids(self) -> set[str]:
        """Every fee id, penalty fee id and settlement demand id of any profile."""
        if self._contract_ids is None:
            ids: set[str] = set()
            for profile in self.profiles.values():
                for sequences, rows, id_key in (
                        ("fee_sequences", "fees", "fee_id"),
                        ("settlement_demand_sequences", "settlement_demands", "settlement_demand_id")):
                    for sequence in _dicts(profile.get(sequences)):
                        for contract in _dicts(sequence.get(rows)):
                            for value in (contract.get(id_key), *(
                                    step.get("penalty_fee_id")
                                    for step in _dicts(contract.get("non_payment_sequence")))):
                                if _text(value) is not None:
                                    ids.add(value)
            self._contract_ids = ids
        return self._contract_ids

    def posting_direction(self, rule: Any) -> Optional[str]:
        """`PURCHASE` when a posting rule debits `customer_funds` (that ledger
        is its source), `REFUND` when it credits it (its destination), else
        None. The other ledger of the rule may be any ledger (ADR-0012
        decision 32); a rule between `customer_funds` and itself moves
        nothing and is neither. A rule triggered by a root, a channel message
        id, a fee or a settlement demand of any profile is neither. So is a
        rule whose `amount_basis` is `fee_amount`: the run posts such a rule
        for the amount of the fee its trigger names, and an intent id names
        none, so it posts nothing (`PipelineExecutor._amount_for_trigger`)."""
        rule = _mapping(rule)
        trigger_id = _text(rule.get("trigger_id"))
        if trigger_id is None or trigger_id in RESERVED_INTENT_IDS or trigger_id in self.contract_ids():
            return None
        if rule.get("amount_basis") == FEE_AMOUNT_BASIS:
            return None
        source, destination = _text(rule.get("source_ledger_ref")), _text(rule.get("destination_ledger_ref"))
        if source is None or destination is None or source == destination:
            return None
        if source == CUSTOMER_FUNDS_LEDGER_REF:
            return PURCHASE
        if destination == CUSTOMER_FUNDS_LEDGER_REF:
            return REFUND
        return None

    def posting_triggers(self, profile: Any) -> dict[str, list[str]]:
        """The triggers of the purchase postings and of the refund postings
        of an issuer profile: the ids a posting of that direction runs on."""
        found: dict[str, list[str]] = {PURCHASE: [], REFUND: []}
        for rule in _dicts(_mapping(profile).get("posting_rules")):
            direction = self.posting_direction(rule)
            if direction is not None and rule["trigger_id"] not in found[direction]:
                found[direction].append(rule["trigger_id"])
        return found

    def forwarded_as(self, profile: Any, instrument: Optional[Key] = None) -> dict[str, dict[str, list[str]]]:
        """For each direction: incoming id -> the purchase (or refund) ids the
        profile forwards it as.

        The run time hands a product the id of each synchronous leg it
        forwards, beside the incoming id, as a trigger of its stages; a leg to
        a local sink forwards nothing and an asynchronous leg is resolved
        later, as another arrival (`PipelineExecutor._commit_path`). So a
        posting triggered by an id the profile forwards a message as runs
        when the message arrives. Roots and channel message ids are left out.
        With `instrument`, a leg whose role that product binds to the local
        sink is left out; without it no binding is known and the leg counts."""
        triggers = self.posting_triggers(profile)
        found: dict[str, dict[str, list[str]]] = {PURCHASE: {}, REFUND: {}}
        for intent in _dicts(_mapping(profile).get("transaction_intents")):
            incoming = _text(intent.get("intent_id"))
            if incoming is None or incoming in RESERVED_INTENT_IDS:
                continue
            for leg in _dicts(intent.get("destinations")):
                outgoing = _text(leg.get("outgoing_intent_id"))
                if outgoing is None or leg.get("routing_completion_mode") not in (None, _SYNCHRONOUS):
                    continue
                if instrument is not None:
                    resolved, target, _role = self.resolve(
                        instrument, leg.get("destination_role"), instrument=instrument,
                        origin=None, upstream=None)
                    if resolved and target is None:
                        continue  # the local sink
                for direction in DIRECTIONS:
                    if outgoing in triggers[direction]:
                        ids = found[direction].setdefault(incoming, [])
                        if outgoing not in ids:
                            ids.append(outgoing)
        return found

    def posted_ids(self, profile: Any, instrument: Optional[Key] = None) -> dict[str, list[str]]:
        """The purchase ids and the refund ids of an issuer profile (spec 97
        §Fitting kits to existing routes): the triggers of its postings of
        each direction, then the ids it forwards as one of them."""
        found = self.posting_triggers(profile)
        for direction, forwarded in self.forwarded_as(profile, instrument).items():
            found[direction].extend(i for i in forwarded if i not in found[direction])
        return found

    def posted_by(self, instrument: Key) -> dict[str, list[str]]:
        """The purchase ids and the refund ids of the profile an instrument
        binds, as that instrument runs it."""
        return self.posted_ids(self.profile_of(instrument), instrument if instrument in self.products else None)

    # -- resolution ------------------------------------------------------------

    def selector_target(self, selector: Any) -> tuple[bool, Optional[Key]]:
        """`(resolved, target)` of a role selector. A local sink resolves to
        no product; a selector that names no existing product does not resolve."""
        key = selector_key(selector)
        if key is None:
            return False, None
        agent_id, product_id, local = key
        if local:
            return True, None
        target = self.key_of(product_id, agent_id)
        return target is not None, target

    def resolve(self, product: Key, role: Any, *, instrument: Optional[Key],
                origin: Optional[Key], upstream: Optional[Key]) -> tuple[bool, Optional[Key], Optional[str]]:
        """Resolve a `destination_role` at `product`.

        Returns `(resolved, target, instrument_role)`: `target` is None for a
        local sink, and `instrument_role` is `<role>` when the reference was
        `ctx.instrument.<role>`."""
        role = _text(role)
        if role is None:
            return False, None, None
        if not role.startswith(CONTEXT_REF_PREFIX):
            resolved, target = self.selector_target(entity_roles_of(self.products.get(product)).get(role))
            return resolved, target, None
        of_the_walk = {CTX_INSTRUMENT: instrument, CTX_ORIGIN: origin, CTX_UPSTREAM: upstream}
        if role in of_the_walk:
            # Absent (`ctx.upstream` at the origin) or not a product of the document.
            target = of_the_walk[role] if of_the_walk[role] in self.products else None
            return target is not None, target, None
        name = instrument_role_name(role)
        if name is not None:
            resolved, target = self.selector_target(
                entity_roles_of(self.products.get(instrument)).get(name) if instrument is not None else None)
            return resolved, target, name
        # `ctx.pop` names no product; anything else is no context reference.
        return False, None, None

    # -- walk ------------------------------------------------------------------

    def walk(self, start: Key, incoming: str, *, instrument: Optional[Key] = None,
             origin: Optional[Key] = None, upstream: Optional[Key] = None) -> Walk:
        """Follow `incoming` from `start` over every destination leg, to any
        depth. `origin` is the channel of the root (`start` when omitted)."""
        found = Walk()
        budget = [_VISIT_BUDGET]
        self._visit(found, start, incoming, instrument, origin if origin is not None else start,
                    upstream, (), budget)
        return found

    def _visit(self, found: Walk, key: Key, incoming: str, instrument: Optional[Key],
               origin: Key, upstream: Optional[Key], path: tuple, budget: list[int]) -> None:
        node = (key, incoming)
        budget[0] -= 1
        if node in path or budget[0] < 0:
            found.followed = False  # a cycle (E_PIPELINE_ROUTE_CYCLE), or given up
            return
        path = path + (node,)
        arrivals = found.arrivals.setdefault(key, [])
        if incoming not in arrivals:
            arrivals.append(incoming)
        if key == instrument and incoming not in found.arriving_ids:
            found.arriving_ids.append(incoming)
        profile = self.profile_of(key) if self.executable else None
        if profile is None:
            return
        intent = next((i for i in _dicts(profile.get("transaction_intents"))
                       if i.get("intent_id") == incoming), None)
        legs = _dicts(intent.get("destinations")) if intent is not None else []
        # The loader's pool (`_RouteWalker._visit`): the incoming id and every
        # id the product forwards it as trigger the product's rules.
        pool = {incoming, *(o for o in (_text(leg.get("outgoing_intent_id")) for leg in legs) if o)}
        self._read_contracts(found, key, profile, pool, instrument, origin, set(), budget)
        for leg in legs:
            outgoing = _text(leg.get("outgoing_intent_id"))
            role = leg.get("destination_role")
            resolved, target, instrument_role = self.resolve(
                key, role, instrument=instrument, origin=origin, upstream=upstream)
            if instrument_role is not None:
                self._note_role(
                    found, found.instrument_roles, instrument_role, instrument,
                    f"the profile of product '{key[1]}' forwards '{incoming}' to "
                    f"{CTX_INSTRUMENT}.{instrument_role}")
            found.legs.append((*key, incoming, role if isinstance(role, str) else None, outgoing,
                               *(target or (None, None))))
            if not resolved or outgoing is None:
                found.followed = False
                continue
            if target is None:
                continue  # local sink: nothing is forwarded
            self._visit(found, target, outgoing, instrument, origin, key, path, budget)

    def _note_role(self, found: Walk, into: list[str], role: str, instrument: Optional[Key],
                   reader: str) -> None:
        """Record a role read through `ctx.instrument.<role>`, what reads it,
        and whether the instrument binds it."""
        if role not in into:
            into.append(role)
        readers = found.role_readers.setdefault(role, [])
        if reader not in readers:
            readers.append(reader)
        if (role not in entity_roles_of(self.products.get(instrument))
                and role not in found.unbound_instrument_roles):
            found.unbound_instrument_roles.append(role)

    def triggered_contracts(self, profile: Any, pool: Iterable[str]) -> tuple[
            list[tuple[str, str, dict[str, Any]]], list[str]]:
        """The fees and settlement demands of a profile that `pool` triggers,
        as the loader's static walk chains them (`_RouteWalker._check_rules`):
        a fee on an id of the pool or on a fee already triggered, a demand on
        either or on a demand already triggered. Returns the contracts as
        `(kind, id, mapping)` and the ids of the demands among them."""
        triggers = {i for i in pool if isinstance(i, str)}
        found: list[tuple[str, str, dict[str, Any]]] = []
        demand_ids: list[str] = []
        for kind, sequences, rows, id_key in (
                ("fee", "fee_sequences", "fees", "fee_id"),
                ("settlement demand", "settlement_demand_sequences", "settlement_demands",
                 "settlement_demand_id")):
            for sequence in _dicts(_mapping(profile).get(sequences)):
                for contract in _dicts(sequence.get(rows)):
                    contract_id = _text(contract.get(id_key))
                    ids = contract.get("trigger_ids")
                    ids = [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else []
                    if contract_id is None or not triggers & set(ids):
                        continue
                    triggers.add(contract_id)
                    found.append((kind, contract_id, contract))
                    if kind != "fee":
                        demand_ids.append(contract_id)
        return found, demand_ids

    def _read_contracts(self, found: Walk, key: Key, profile: dict[str, Any], pool: Iterable[str],
                        instrument: Optional[Key], origin: Optional[Key],
                        seen: set[tuple[Key, str]], budget: list[int]) -> None:
        """Record the roles the fees and settlement demands `pool` triggers
        at `key` read through `ctx.instrument.<role>`, and follow each
        demand among them to the rules it triggers when it is paid, at the
        products the loader's walk runs them at (`_follow_demands`: the
        instrument, the origin, the product that issued the demand and the
        products the instrument binds)."""
        contracts, demand_ids = self.triggered_contracts(profile, pool)
        for kind, contract_id, contract in contracts:
            for field_name in (_FEE_ROLE_FIELDS if kind == "fee" else _DEMAND_ROLE_FIELDS):
                role = instrument_role_name(contract.get(field_name))
                if role is not None:
                    self._note_role(
                        found, found.contract_roles, role, instrument,
                        f"{kind} '{contract_id}' of the profile of product '{key[1]}' names "
                        f"{CTX_INSTRUMENT}.{role} as its {field_name}")
        for demand_id in demand_ids:
            later: list[Key] = [k for k in (instrument, origin, key) if k in self.products]
            for selector in entity_roles_of(self.products.get(instrument)).values():
                target = self.selector_target(selector)[1]
                if target is not None:
                    later.append(target)
            for product in dict.fromkeys(later):
                budget[0] -= 1
                if (product, demand_id) in seen or budget[0] < 0:
                    continue
                seen.add((product, demand_id))
                follow_up = self.profile_of(product)
                if follow_up is not None:
                    self._read_contracts(found, product, follow_up, {demand_id}, instrument, origin,
                                         seen, budget)

    def route(self, channel: Key, instrument: Key, message: Message) -> Route:
        return Route(channel, instrument, message,
                     self.walk(channel, message.message_id, instrument=instrument))

    def routes(self, *, money_moving_only: bool = False) -> list[Route]:
        """Every route of the document: channel, accepted instrument, message."""
        out: list[Route] = []
        for channel in self.channels():
            messages = [m for m in self.messages(channel) if m.money_moving or not money_moving_only]
            for instrument in self.accepted_instruments(channel):
                out.extend(self.route(channel, instrument, message) for message in messages)
        return out

    def money_moving_deliveries(self) -> dict[Delivery, list[str]]:
        """The destination legs over which a money-moving message of a route
        is handed to the route's instrument, each with the directions
        (`PURCHASE`, `REFUND`) it is handed over for.

        A leg is named as a profile authors it: the profile the forwarding
        product binds, the incoming intent id, the destination role and the
        outgoing intent id. The outgoing id is the id the instrument receives
        the purchase or the refund under."""
        found: dict[Delivery, list[str]] = {}
        for route in self.routes(money_moving_only=True):
            for vendor_id, product_id, incoming, role, outgoing, *target in route.walk.legs:
                if tuple(target) != route.instrument or outgoing is None:
                    continue
                profile_id = _text(self.products[(vendor_id, product_id)].get("pipeline_profile_id"))
                directions = found.setdefault((profile_id, incoming, role, outgoing), [])
                if route.message.direction not in directions:
                    directions.append(route.message.direction)
        return found


# ------------------------------------------------------------------ mismatches


def _party(key: Key) -> dict[str, str]:
    return {"vendor_id": key[0], "product_id": key[1]}


def _quoted(ids: list[str]) -> str:
    return ", ".join(f"'{i}'" for i in ids)


def _same(left: Any, right: Any) -> bool:
    """Whether two parsed values are equal. A value that cannot be compared
    (a draft that contains itself) counts as changed."""
    try:
        return bool(left == right)
    except RecursionError:
        return False


@dataclass(frozen=True)
class _Mismatch:
    """One mismatch of a document, with the route it is on."""

    entry: dict[str, Any]
    #: The legs of the route's walk: its path.
    legs: tuple[Any, ...]
    #: The channel, the instrument and every product the walk visited.
    products: tuple[Key, ...]


def _mismatches(world: World) -> dict[tuple[Key, Key, str], _Mismatch]:
    """Every mismatch of a document, keyed by (channel, instrument, message)."""
    found: dict[tuple[Key, Key, str], _Mismatch] = {}
    for route in world.routes(money_moving_only=True):
        walk = route.walk
        # A route that cannot be followed or misses the instrument is the
        # loader's to report.
        if not walk.followed or not walk.reached:
            continue
        profile_id = _text(world.products[route.instrument].get("pipeline_profile_id"))
        if profile_id is None or profile_id not in world.profiles:
            continue
        direction = route.message.direction
        # The ids a posting of that direction runs on, and the ids the
        # instrument's profile forwards as one of them: a message that
        # arrives under either moves the balance (ADR-0012 decision 32).
        profile = world.profiles[profile_id]
        triggers = world.posting_triggers(profile)[direction]
        forwarded = world.forwarded_as(profile, route.instrument)[direction]
        posted = triggers + [i for i in forwarded if i not in triggers]
        if set(walk.arriving_ids) & set(posted):
            continue
        arriving = list(walk.arriving_ids)
        what = "purchase" if direction == PURCHASE else "refund"
        text = (
            f"{route.message.message_id} from channel '{route.channel[1]}' reaches instrument "
            f"'{route.instrument[1]}' as {_quoted(arriving)}, and profile '{profile_id}' posts a "
            f"{what} " + (f"on {_quoted(triggers)}" if triggers else "on no intent id")
            + (f" (also when it receives {_quoted(list(forwarded))}, which it forwards as one of them)"
               if forwarded else "")
            + f": {CONSEQUENCES[direction]}.")
        entry = {
            "channel": _party(route.channel),
            "instrument": _party(route.instrument),
            "message": route.message.message_id,
            "direction": direction,
            "arriving_ids": arriving,
            "pipeline_profile_id": profile_id,
            "posted_ids": list(posted),
            "consequence": CONSEQUENCES[direction],
            "text": text,
        }
        products = tuple(dict.fromkeys((route.channel, route.instrument, *walk.arrivals)))
        found[(route.channel, route.instrument, route.message.message_id)] = _Mismatch(
            entry, tuple(walk.legs), products)
    return found


def _touched(before: World, after: World, products: Iterable[Key]) -> bool:
    """Whether the batch created or changed one of `products`: the product is
    new, its mapping differs, or the profile it binds differs."""
    for key in products:
        if key not in before.products:
            return True
        if not _same(before.products[key], after.products.get(key)):
            return True
        if not _same(before.profile_of(key), after.profile_of(key)):
            return True
    return False


def route_mismatches(before: Optional[dict[str, Any]], after: dict[str, Any]) -> list[dict[str, Any]]:
    """The route mismatches a batch leaves (spec 97 §Mismatch report).

    A mismatch is a route on which a money-moving message reaches an
    instrument and none of the ids it arrives under, and none of the ids the
    instrument's profile forwards it as, is among the ids that profile posts
    on for the same direction: the triggers of its postings that debit
    `customer_funds` for a purchase and credit it for a refund, whatever the
    other ledger (ADR-0012 decision 32). The list holds the
    mismatches the batch introduced and those on a route whose channel,
    instrument or path the batch created or changed. A mismatch that was in
    `before` is left out only when its entry and its path are the same and the
    batch changed none of the products on the route (the channel, the
    instrument, every product the message visits) and none of the profiles
    they bind. Sorted by channel, instrument, message."""
    world = World(after)
    left = _mismatches(world)
    if not left:
        return []
    earlier_world = World(before if isinstance(before, dict) else None)
    earlier = _mismatches(earlier_world)
    reported: list[dict[str, Any]] = []
    for key, found in sorted(left.items()):
        was = earlier.get(key)
        if (was is None or was.entry != found.entry or was.legs != found.legs
                or _touched(earlier_world, world, found.products)):
            reported.append(found.entry)
    return reported
