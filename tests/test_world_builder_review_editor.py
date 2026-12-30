"""World Builder review fixes: spec 97 acceptance criteria 27 (the part a
Python test can hold), 28, 29 and 30 (handoff 98 §Review fixes; ADR-0012
decisions 26-29).

Written from the text of spec 97 (§Companion fixes, §Delete, §Editor UI,
§Money facts, criteria 27-30). Every test drives the REST routes of §Session
API through `TestClient(engine.world_builder.service.app)`, the way the editor
UI does. The simulation tests export the edited world, load it with the real
loader and run it in the real engine.

Criterion 27 here is the catalog side: what `GET /session/{id}/operations`
publishes is enough to build each of the five forms without raw JSON, with
existing parties chosen from the offered entries only, and the forms preview.
The walker below is this file's own reading of the published vocabulary
(`x-ref`, `x-new-id`, `x-choice`, `x-when`, `x-required`, `x-any-of`,
`x-money-fact`, `x-shape`, `x-open-shape`); it shares no code with the service.

Ids of shipped worlds are read from the document in the test. New ids are this
file's own.
"""

from __future__ import annotations

import asyncio
import copy
import re
from pathlib import Path
from typing import Any, Iterator, Optional

import pytest
import yaml
from fastapi.testclient import TestClient

from engine.config.loader import load_config_from_string
from engine.simulation.engine import SimulationEngine
from engine.world_builder.editor.session import store
from engine.world_builder.service import app

REPO = Path(__file__).resolve().parents[1]
DEFAULT_WORLD = REPO / "configs" / "prototype_v3_runtime_example.yaml"
SPEC_97 = REPO / "docs" / "spec" / "97-world-builder-editor.md"

DEFAULT = "prototype_v3_runtime_example"
FIXTURE = "v3_pipeline_full"

PREPAID = "RetailPayment-Card-Prepaid"
CHANNEL = "SinkChannelProduct"
CUSTODIAN = "CustodianProduct"
PRODUCT_CLASSES = ("GenericProduct", PREPAID, "SinkProduct", CHANNEL, CUSTODIAN)

#: The five forms of criterion 27.
C27_FORMS = ("create_vendor", "create_pop", "kit_prepaid_issuer", "kit_channel",
             "kit_four_party_card_path")


# ------------------------------------------------------------------ fixtures


@pytest.fixture(autouse=True)
def drafts_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Nothing is written outside pytest's tmp_path."""
    directory = tmp_path / "drafts"
    monkeypatch.setenv("PAYMENTS_MOGUL_WB_DRAFTS_DIR", str(directory))
    return directory


_OPENED: list[str] = []


@pytest.fixture(autouse=True)
def close_own_sessions() -> Iterator[None]:
    yield
    while _OPENED:
        session_id = _OPENED.pop()
        try:
            store.close(session_id, on_dirty="discard")
        except Exception:  # already closed
            pass


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


# ------------------------------------------------------------------- helpers


def op(name: str, **args: Any) -> dict[str, Any]:
    return {"op": name, "args": args}


def open_session(client: TestClient, template: str) -> dict[str, Any]:
    response = client.post("/session/open", json={"template": template})
    assert response.status_code == 200, response.text
    state = response.json()
    _OPENED.append(state["session_id"])
    return state


def get_state(client: TestClient, session_id: str) -> dict[str, Any]:
    response = client.get(f"/session/{session_id}")
    assert response.status_code == 200, response.text
    return response.json()


def doc_of(state: dict[str, Any]) -> dict[str, Any]:
    return state["document"]["parsed"]


def text_of(state: dict[str, Any]) -> str:
    return state["document"]["yaml_text"]


def post_preview(client: TestClient, session_id: str, *operations: dict[str, Any]) -> Any:
    return client.post(f"/session/{session_id}/preview", json={"operations": list(operations)})


def preview(client: TestClient, session_id: str, *operations: dict[str, Any]) -> dict[str, Any]:
    response = post_preview(client, session_id, *operations)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["preview_id"]
    return body


def refusal(client: TestClient, session_id: str, *operations: dict[str, Any]) -> dict[str, Any]:
    """A batch that cannot be applied: no preview is made, the reason is named."""
    response = post_preview(client, session_id, *operations)
    assert 400 <= response.status_code < 500, response.text
    body = response.json()
    assert body.get("ok") is False and "preview_id" not in body, body
    refused = body["refusal"]
    assert isinstance(refused["reason"], str) and refused["reason"]
    return refused


def confirm(client: TestClient, session_id: str, preview_id: str) -> dict[str, Any]:
    response = client.post(f"/session/{session_id}/apply", json={"preview_id": preview_id})
    assert response.status_code == 200, response.text
    return response.json()


def undo(client: TestClient, session_id: str) -> dict[str, Any]:
    response = client.post(f"/session/{session_id}/undo")
    assert response.status_code == 200, response.text
    return response.json()


def export(client: TestClient, session_id: str) -> str:
    response = client.post(f"/session/{session_id}/export")
    assert response.status_code == 200, response.text
    body = response.json()
    text = body["normalized_yaml"]
    assert isinstance(text, str) and text.strip()
    return text


def catalog(client: TestClient, session_id: str) -> dict[str, Any]:
    response = client.get(f"/session/{session_id}/operations")
    assert response.status_code == 200, response.text
    return response.json()


def entry_of(cat: dict[str, Any], name: str) -> dict[str, Any]:
    found = [e for e in cat["operations"] + cat["kits"] if e["name"] == name]
    assert len(found) == 1, f"the catalog names {name} {len(found)} times"
    return found[0]


def error_codes(report: dict[str, Any]) -> list[str]:
    return [e["code"] for e in report["errors"]]


def vendors(doc: dict[str, Any]) -> list[dict[str, Any]]:
    return doc["world"]["vendor_agents"]


def pops(doc: dict[str, Any]) -> list[dict[str, Any]]:
    return doc["world"]["pops"]


def products(doc: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    return [(v, p) for v in vendors(doc) for p in v["products"]]


def find_product(doc: dict[str, Any], product_id: str) -> Optional[tuple[dict[str, Any], dict[str, Any]]]:
    for vendor, product in products(doc):
        if product["product_id"] == product_id:
            return vendor, product
    return None


def find_pop(doc: dict[str, Any], pop_id: str) -> Optional[dict[str, Any]]:
    return next((p for p in pops(doc) if p["pop_id"] == pop_id), None)


def profile(doc: dict[str, Any], profile_id: str) -> dict[str, Any]:
    return next(p for p in doc["pipeline"]["pipeline_profiles"] if p["pipeline_profile_id"] == profile_id)


def roles_of(product: dict[str, Any]) -> dict[str, Any]:
    return (product.get("pipeline_role_bindings") or {}).get("entity_roles") or {}


def custodians(doc: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    return [(v, p) for v, p in products(doc) if p["product_class"] == CUSTODIAN]


def opening_rows(doc: dict[str, Any], holder_id: str) -> list[dict[str, Any]]:
    return [row for _, p in custodians(doc) for row in (p.get("deposit_opening_balances") or [])
            if row["holder_id"] == holder_id]


def demand(doc: dict[str, Any], demand_id: str) -> list[tuple[str, dict[str, Any]]]:
    """Every settlement demand of that id, with the profile that authors it."""
    return [(prof["pipeline_profile_id"], sd)
            for prof in doc["pipeline"]["pipeline_profiles"]
            for seq in prof.get("settlement_demand_sequences") or []
            for sd in seq.get("settlement_demands") or []
            if sd["settlement_demand_id"] == demand_id]


# ---------------------------------------------------------------- simulation


async def run_ticks(yaml_text: str, ticks: int) -> list[dict[str, Any]]:
    """Load with the real loader, run the real engine, return every event."""
    cfg, _ = load_config_from_string(yaml_text)
    engine = SimulationEngine(cfg)
    engine.state_from_idle()
    queue = engine.subscribe()
    events: list[dict[str, Any]] = []
    for _ in range(ticks):
        await engine._run_one_tick(next_day_mode=True)
        while True:
            try:
                events.append(queue.get_nowait())
            except asyncio.QueueEmpty:
                break
    engine.unsubscribe(queue)
    return events


def events_named(events: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    return [e["data"] for e in events if e["event"] == name]


def money(value: Any) -> float:
    return float(value["amount"]) if isinstance(value, dict) else float(value)


# ===================================================================== C27
# The form walker: this file's reading of the published vocabulary.

MISSING: Any = object()


class Typed:
    """An id typed into a picker: it names a party the same call creates, so
    no entry of the draft can offer it."""

    def __init__(self, value: str) -> None:
        self.value = value


SCOPE_KEYS = {"vendor", "product", "profile", "pop", "intent", "holder", "opening_products"}
REF_OPTION_KEYS = {"kind", "classes", "where", "context", "also", "keys_of", "of"}
SCALARS = {"string", "number", "integer", "boolean"}


def path_text(path: tuple[Any, ...]) -> str:
    out = ""
    for part in path:
        out += f"[{part}]" if isinstance(part, int) else (f".{part}" if out else str(part))
    return out


def control_of(schema: dict[str, Any]) -> str:
    """The one control a schema takes, or an AssertionError when a form could
    only take the value as raw JSON."""
    assert isinstance(schema, dict), f"not a schema: {schema!r}"
    if schema.get("x-open-shape"):
        return "open"
    if "anyOf" in schema:
        shape = schema.get("x-shape")
        assert shape in ("money", "text"), f"an anyOf with no known shape: {schema}"
        return "money" if shape == "money" else "text-or-number"
    kind = schema.get("type")
    assert isinstance(kind, str), f"a schema without one type: {schema}"
    if kind == "string":
        if "x-ref" in schema:
            return "picker"
        if "enum" in schema:
            return "select"
        return "text"
    if kind in SCALARS:
        return kind
    if kind == "array":
        items = schema.get("items")
        assert isinstance(items, dict), f"a list without a row shape: {schema}"
        if items.get("type") == "string" and "enum" in items:
            return "multi-select"
        return "rows"
    assert kind == "object", f"unknown type {kind!r}"
    extra = schema.get("additionalProperties")
    if extra is False:
        # Closed: one field per declared property, and nothing else is taken.
        assert isinstance(schema.get("properties"), dict), f"a closed object that declares no fields: {schema}"
        return "group"
    assert isinstance(extra, dict) and isinstance(schema.get("propertyNames"), dict), (
        f"an object that is neither a closed group nor a map with a key and a value shape: {schema}")
    return "map"


def walk(schema: dict[str, Any], path: tuple[Any, ...] = ()) -> Iterator[tuple[tuple[Any, ...], dict[str, Any], str]]:
    """Every schema of an argument tree with its control, at every depth."""
    control = control_of(schema)
    yield path, schema, control
    if control in ("rows", "multi-select"):
        if control == "rows":
            yield from walk(schema["items"], path + ("[]",))
    elif control in ("group", "map"):
        for name, sub in (schema.get("properties") or {}).items():
            yield from walk(sub, path + (name,))
        if control == "map":
            assert control_of(schema["propertyNames"]) in ("text", "picker", "select"), (
                f"{path_text(path)}: a map key that is not a text or a choice")
            yield from walk(schema["additionalProperties"], path + ("{}",))


def is_empty(value: Any) -> bool:
    if value is MISSING or value is None or value == "" or value == [] or value == {}:
        return True
    if isinstance(value, dict):
        return all(is_empty(v) for v in value.values())
    if isinstance(value, list):
        return all(is_empty(v) for v in value)
    return False


class Form:
    """One form filled from a catalog entry. It fills what the catalog marks
    as required (JSON Schema `required`, `x-required`, an `always` money fact,
    a required choice) and what the author answers; it takes every reference
    from the entries the catalog offers for that field."""

    def __init__(self, entry: dict[str, Any], helpers: dict[str, Any],
                 answers: Optional[dict[str, Any]] = None) -> None:
        self.entry = entry
        self.schema = entry["arguments"]
        self.refs = helpers["references"]
        self.answers = dict(answers or {})
        self.used: set[str] = set()
        self.picks: list[tuple[str, Any, list[Any]]] = []
        self.typed: list[tuple[str, str]] = []
        self.marked: dict[str, str] = {}
        self._prev: Any = {}

    # -- reading the previous pass (conditions and scopes name arguments)

    def _lookup(self, path: tuple[Any, ...]) -> Any:
        value = self._prev
        for part in path:
            if isinstance(value, dict) and part in value:
                value = value[part]
            elif isinstance(value, list) and isinstance(part, int) and part < len(value):
                value = value[part]
            else:
                return MISSING
        return value

    def _resolve(self, name: str, chain: list[tuple[tuple[Any, ...], dict[str, Any]]]) -> Any:
        """An argument name is looked up in the object that holds the field,
        then in each enclosing object, out to the operation's arguments."""
        parts = tuple(name.split("."))
        for at, schema in reversed(chain):
            if parts[0] in (schema.get("properties") or {}):
                return self._lookup(at + parts)
        raise AssertionError(f"{self.entry['name']}: no enclosing object declares the argument {name!r}")

    def _holds(self, condition: Any, chain: list[tuple[tuple[Any, ...], dict[str, Any]]]) -> bool:
        if condition is True:
            return True
        assert isinstance(condition, dict) and condition, f"a condition that is not a mapping: {condition!r}"
        for name, wanted in condition.items():
            value = self._resolve(name, chain)
            if wanted is True:
                ok = not is_empty(value)
            elif wanted is False:
                ok = is_empty(value)
            else:
                assert isinstance(wanted, list), f"a condition value that is not a list or a boolean: {wanted!r}"
                ok = value is not MISSING and value in wanted
            if not ok:
                return False
        return True

    # -- what a picker offers

    def offered_entries(self, mark: dict[str, Any],
                        chain: list[tuple[tuple[Any, ...], dict[str, Any]]]) -> list[dict[str, Any]]:
        kind = mark["kind"]
        assert kind in self.refs, f"the catalog helpers hold no entries of kind {kind!r}"
        entries = list(self.refs[kind])
        if "classes" in mark:
            entries = [e for e in entries if e.get("product_class") in mark["classes"]]
        for field, wanted in (mark.get("where") or {}).items():
            entries = [e for e in entries if e.get(field) == wanted]
        for scope in [k for k in mark if k not in REF_OPTION_KEYS]:
            assert scope in SCOPE_KEYS, f"unknown x-ref key {scope!r}"
            value = self._resolve(mark[scope], chain)
            if is_empty(value):
                if "keys_of" in mark:
                    entries = []
                continue
            entries = [e for e in entries if scope in e and (
                e[scope] == value or (isinstance(e[scope], list) and value in e[scope]))]
        return entries

    def offered(self, mark: dict[str, Any],
                chain: list[tuple[tuple[Any, ...], dict[str, Any]]]) -> list[Any]:
        ids: list[Any] = []
        for e in self.offered_entries(mark, chain):
            if e["id"] not in ids:
                ids.append(e["id"])
        if mark.get("context"):
            ids += [e["id"] for e in self.refs["context_role"] if e["id"] not in ids]
        ids += [token for token in mark.get("also") or [] if token not in ids]
        if "keys_of" in mark:
            typed = self._resolve(mark["keys_of"], chain)
            if isinstance(typed, dict):
                ids += [key for key in typed if key not in ids]
        return ids

    # -- answers

    def _answer(self, path: tuple[Any, ...], suffix: str = "") -> Any:
        key = path_text(path) + suffix
        if key in self.answers:
            self.used.add(key)
            return self.answers[key]
        return MISSING

    def _answered_below(self, path: tuple[Any, ...]) -> bool:
        key = path_text(path)
        return any(k == key or k.startswith((key + ".", key + "[", key + "{", key + "?"))
                   for k in self.answers)

    # -- filling

    def build(self) -> dict[str, Any]:
        for _ in range(10):
            self.picks, self.typed, self.marked = [], [], {}
            current = self._group(self.schema, (), [])
            if current == self._prev:
                unused = set(self.answers) - self.used
                assert not unused, f"{self.entry['name']}: answers no field of the form takes: {sorted(unused)}"
                return current
            self._prev = current
        raise AssertionError(f"{self.entry['name']}: the form does not settle")

    def _group(self, schema: dict[str, Any], path: tuple[Any, ...],
               chain: list[tuple[tuple[Any, ...], dict[str, Any]]]) -> dict[str, Any]:
        chain = chain + [(path, schema)]
        properties = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        assert required <= set(properties), f"{path_text(path)}: required names no field: {required - set(properties)}"

        chosen: set[str] = set()
        excluded: set[str] = set()
        forced_true: set[str] = set()
        for choice in schema.get("x-choice") or []:
            options = choice["options"]
            for option in options:
                assert set(option["keys"]) <= set(properties), f"{path_text(path)}: a choice names no field"
            label = self._answer(path, "?")
            if label is MISSING:
                picked = next((o for o in options if any(self._answered_below(path + (k,)) for k in o["keys"])), None)
                if picked is None and choice.get("required"):
                    picked = options[0]
            else:
                picked = next(o for o in options if o["label"] == label)
            for option in options:
                if option is picked:
                    chosen |= set(option["keys"])
                    if all(properties[k].get("type") == "boolean" for k in option["keys"]):
                        forced_true |= set(option["keys"])
                else:
                    excluded |= set(option["keys"])
            excluded -= chosen
            if picked is not None:
                excluded -= {k for k in picked.get("with") or [] if self._answered_below(path + (k,))}

        included: list[str] = []
        for name, sub in properties.items():
            at = path + (name,)
            if "x-when" in sub and not self._holds(sub["x-when"], chain):
                continue
            if name in excluded:
                continue
            why = None
            if name in required:
                why = "required"
            elif "x-required" in sub and self._holds(sub["x-required"], chain):
                why = "x-required"
            elif (sub.get("x-money-fact") or {}).get("required") == "always":
                why = "money fact"
            if why:
                self.marked[path_text(at)] = why
            if why or name in chosen or self._answered_below(at):
                included.append(name)
        for rule in schema.get("x-any-of") or []:
            assert set(rule["keys"]) <= set(properties), f"{path_text(path)}: x-any-of names no field"
            if "when" in rule and not self._holds(rule["when"], chain):
                continue
            if not any(k in included for k in rule["keys"]):
                included.append(rule["keys"][0])

        value: dict[str, Any] = {}
        for name in properties:
            if name in included:
                value[name] = True if name in forced_true else self._value(properties[name], path + (name,), chain)
        return value

    def _value(self, schema: dict[str, Any], path: tuple[Any, ...],
               chain: list[tuple[tuple[Any, ...], dict[str, Any]]]) -> Any:
        control = control_of(schema)
        name = path_text(path)
        assert control != "open", f"{self.entry['name']}.{name}: the form would need raw JSON"
        answer = self._answer(path)
        if control == "money":
            return 1.0 if answer is MISSING else answer
        if control == "text-or-number":
            return "5411" if answer is MISSING else answer
        if control == "picker":
            mark = schema["x-ref"]
            ids = self.offered(mark, chain)
            if isinstance(answer, Typed):
                self.typed.append((name, answer.value))
                return answer.value
            if callable(answer):
                value = answer(self.offered_entries(mark, chain))
            elif answer is not MISSING:
                value = answer
            else:
                assert ids, f"{self.entry['name']}.{name}: a required reference and the catalog offers no entry"
                value = ids[0]
            self.picks.append((name, value, ids))
            return value
        if control == "select":
            return schema["enum"][0] if answer is MISSING else answer
        if control == "text":
            if answer is not MISSING:
                return answer
            if "x-new-id" in schema:
                return "rv_" + re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
            return "2026-01-01" if schema.get("format") == "date" else f"Review {path[-1]}"
        if control == "integer":
            return 1 if answer is MISSING else answer
        if control == "number":
            return 1.0 if answer is MISSING else answer
        if control == "boolean":
            return True if answer is MISSING else answer
        if control == "multi-select":
            return [schema["items"]["enum"][0]] if answer is MISSING else answer
        if control == "rows":
            count = self._answer(path, "[#]")
            count = 1 if count is MISSING else count
            return [self._value(schema["items"], path + (i,), chain) for i in range(count)]
        if control == "group":
            return self._group(schema, path, chain)
        assert control == "map"
        value = self._group(schema, path, chain)  # the fixed keys
        keys = self._answer(path, "{}")
        for key in ([] if keys is MISSING else keys):
            value[key] = self._value(schema["additionalProperties"], path + (key,), chain + [(path, schema)])
        return value


def assert_picked_from_offered(form: Form, new_ids: Optional[set[str]] = None) -> None:
    """Every existing party of the form was one of the entries its picker
    offers; an id typed into a picker is one this same form creates."""
    assert form.picks, f"{form.entry['name']}: the form chose no existing party"
    for name, value, ids in form.picks:
        assert value in ids, (
            f"{form.entry['name']}.{name}: {value!r} is not among the entries the catalog offers ({ids})")
    for name, value in form.typed:
        assert value in (new_ids or set()), f"{form.entry['name']}.{name}: {value!r} is typed and names no new id"


# What the author of each form answers. A reference is answered with a
# function of the offered entries, or left to the first offered entry.

def channel_answers(prefix: str = "") -> dict[str, Any]:
    return {
        f"{prefix}accepted_instrument_classes": [PREPAID],
        f"{prefix}message_pattern": "dual_message",
        f"{prefix}capture_delay_days": 2,
        f"{prefix}capture_rate": 0.9,
        f"{prefix}served_needs[#]": 2,
        f"{prefix}served_needs[0].geography": "domestic",
        f"{prefix}served_needs[0].category": "groceries",
        f"{prefix}served_needs[0].presence": "in_person",
        f"{prefix}served_needs[1].geography": "overseas",
        f"{prefix}served_needs[1].category": "travel",
        f"{prefix}served_needs[1].presence": "e_com",
        f"{prefix}coding_table.default.mcc": "5999",
        f"{prefix}coding_table.default.threeds_rate": 0.25,
        f"{prefix}coding_table{{}}": ["travel"],
        f"{prefix}coding_table.travel.mcc": "4511",
        f"{prefix}coding_table.travel.threeds_rate": 0.5,
    }


def funding_rails(doc: dict[str, Any]) -> set[str]:
    """The products instruments of the draft bind as their funding rail."""
    return {roles_of(p)["funding_rail_product"]["product_id"]
            for _, p in products(doc) if "funding_rail_product" in roles_of(p)}


def answers_for(name: str, doc: dict[str, Any]) -> dict[str, Any]:
    rails = funding_rails(doc)
    if name == "create_vendor":
        # A second channel: the profile the shipped channel binds, and its roles. A role
        # that named the shipped channel itself names the new one; any other is picked.
        vendor, shipped = next((v, p) for v, p in products(doc) if p["product_class"] == CHANNEL)
        answers = {"vendor_id": "rv_shop_vendor", "operational": True,
                   "product.product_id": "rv_shop_channel", "product.product_class": CHANNEL,
                   "product.pipeline_profile_id":
                       lambda entries: next(e["id"] for e in entries if e["id"] == shipped["pipeline_profile_id"]),
                   "product.entity_roles{}": list(roles_of(shipped)),
                   **channel_answers("product.")}
        for role, selector in roles_of(shipped).items():
            at = f"product.entity_roles.{role}"
            if selector.get("agent_id") == vendor["vendor_id"]:
                answers[at + "?"], answers[at + ".agent_id"] = "vendor", Typed("rv_shop_vendor")
            elif selector.get("product_id") == shipped["product_id"]:
                answers[at + "?"], answers[at + ".product_id"] = "product", Typed("rv_shop_channel")
            else:
                target = selector["product_id"]
                answers[at + "?"] = "product"
                answers[at + ".product_id"] = lambda entries, target=target: next(
                    e["id"] for e in entries if e["id"] == target)
        return answers
    if name == "create_pop":
        return {
            "pop_count": 5000, "daily_onboard": 0.02, "daily_active": 0.5,
            "daily_transact_amount": 12.5, "refund_to_purchase_ratio": 0.01,
            "own_funds.opening_amount": 50.0, "own_funds.daily_income": 5.0,
            "own_funds.custodian_product.product_id": MISSING,  # first offered custodian
            "own_funds.cash_share": 1.0,
            "spending_needs[#]": 2,
            "spending_needs[0].geography": "domestic", "spending_needs[0].category": "groceries",
            "spending_needs[0].presence": "in_person", "spending_needs[0].share": 0.75,
            "spending_needs[0].avg_ticket": 20.0,
            "spending_needs[1].geography": "overseas", "spending_needs[1].category": "travel",
            "spending_needs[1].presence": "e_com", "spending_needs[1].share": 0.25,
            "spending_needs[1].avg_ticket": 80.0,
            "product_links[#]": 1,
            "product_links[0].product_id": lambda entries: next(e["id"] for e in entries if e.get("instrument")),
            "product_links[0].onboarded_count": 0,
            "product_links[0].load_target_amount": 100.0,
            "product_links[0].loads_per_month": 2,
            "channel_links[#]": 1,
            "channel_links[0].product_id": MISSING,  # first offered channel
            "channel_links[0].spend_share": 1.0,
        }
    if name == "kit_prepaid_issuer":
        return {
            "funding_rail_product.product_id": lambda entries: next(e["id"] for e in entries if e["id"] in rails),
            "customer_funds_cash_opening_amount": 0.0,
            "settlement_claim_opening_amount": 5000.0,
            "fee_claim_opening_amount": 500.0,
            "top_up_backing_cash": True,
        }
    if name == "kit_channel":
        return {**channel_answers(), "destination_role": "ctx.instrument"}
    assert name == "kit_four_party_card_path"
    instruments = {p["product_id"] for _, p in products(doc) if p.get("balance_container_ref")}
    return {**channel_answers("channel."), "scheme.settlement_opening_amount": 0.0,
            "instrument_profile_id": lambda entries: next(e["id"] for e in entries if instruments & set(e["product"])),
            "processor.fee.count_cost.amount": 0.05,
            "processor.fee.payer_role": "ctx.instrument",
            "processor.receipt_opening_amount": 0.0}


def build_form(cat: dict[str, Any], name: str, doc: dict[str, Any],
               answers: Optional[dict[str, Any]] = None) -> tuple[Form, dict[str, Any]]:
    form = Form(entry_of(cat, name), cat["helpers"], answers_for(name, doc) if answers is None else answers)
    return form, form.build()


@pytest.fixture()
def default_session(client: TestClient) -> tuple[str, dict[str, Any], dict[str, Any]]:
    state = open_session(client, DEFAULT)
    return state["session_id"], doc_of(state), catalog(client, state["session_id"])


# --------------------------------------------------------------- C27: shapes


@pytest.mark.parametrize("name", C27_FORMS)
def test_c27_every_argument_at_every_depth_has_a_control_and_none_is_raw_json(
        default_session: tuple[str, dict[str, Any], dict[str, Any]], name: str) -> None:
    _, _, cat = default_session
    entry = entry_of(cat, name)
    assert control_of(entry["arguments"]) == "group"
    seen: dict[str, int] = {}
    for path, schema, control in walk(entry["arguments"]):
        seen[control] = seen.get(control, 0) + 1
        # The one value chapter 40 leaves open is fees[].filter.
        assert control != "open", f"{name}.{path_text(path)}: a raw JSON input that is not a fee filter"
        if control == "group":
            properties = set(schema["properties"])
            assert set(schema.get("required") or []) <= properties
            for choice in schema.get("x-choice") or []:
                assert choice["options"], f"{name}.{path_text(path)}: a choice with no option"
                for option in choice["options"]:
                    assert option["label"] and option["keys"] and set(option["keys"]) <= properties
            for rule in schema.get("x-any-of") or []:
                assert rule["text"] and set(rule["keys"]) <= properties
    # A form of this depth has groups and fields; lists and maps where the spec names them.
    assert seen.get("group", 0) >= 1 and sum(seen.values()) > 5, seen


def test_c27_the_open_shape_is_published_only_for_a_fee_filter(
        default_session: tuple[str, dict[str, Any], dict[str, Any]]) -> None:
    """Chapter 40 leaves one shape open, `fees[].filter`; the catalog marks it
    and nothing else, in any operation or kit."""
    _, _, cat = default_session
    open_paths = []
    for entry in cat["operations"] + cat["kits"]:
        for path, _, control in walk(entry["arguments"]):
            if control == "open":
                open_paths.append((entry["name"], path_text(path)))
    assert open_paths, "the fee filter is the one open shape and is published as one"
    for name, path in open_paths:
        assert path.split(".")[-1] == "filter" and "fee" in name, f"{name}.{path} is a raw JSON input"


def test_c27_lists_maps_and_role_selectors_have_the_shapes_the_spec_names(
        default_session: tuple[str, dict[str, Any], dict[str, Any]]) -> None:
    _, _, cat = default_session

    def at(name: str, *path: str) -> dict[str, Any]:
        schema = entry_of(cat, name)["arguments"]
        for part in path:
            if part == "[]":
                schema = schema["items"]
            elif part == "{}":
                schema = schema["additionalProperties"]
            else:
                schema = schema["properties"][part]
        return schema

    # A list of enum values is a multi-select; a list of rows is rows.
    for name, path in (("create_vendor", ("product", "accepted_instrument_classes")),
                       ("kit_channel", ("accepted_instrument_classes",)),
                       ("kit_four_party_card_path", ("channel", "accepted_instrument_classes"))):
        schema = at(name, *path)
        assert control_of(schema) == "multi-select"
        assert set(schema["items"]["enum"]) == set(PRODUCT_CLASSES)
    for name, path in (("create_pop", ("spending_needs",)), ("create_pop", ("product_links",)),
                       ("create_pop", ("channel_links",)), ("kit_channel", ("served_needs",)),
                       ("create_vendor", ("product", "served_needs")),
                       ("kit_four_party_card_path", ("channel", "served_needs"))):
        schema = at(name, *path)
        assert control_of(schema) == "rows" and control_of(schema["items"]) == "group"

    # A map with authored keys: coding_table (fixed key `default`), entity_roles, instrument_roles.
    for name, path in (("create_vendor", ("product", "coding_table")), ("kit_channel", ("coding_table",)),
                       ("kit_four_party_card_path", ("channel", "coding_table"))):
        schema = at(name, *path)
        assert control_of(schema) == "map"
        assert "default" in schema["properties"], "coding_table has the fixed key default"
        assert control_of(schema["additionalProperties"]) == "group"
        assert set(schema["additionalProperties"]["properties"]) == {"mcc", "threeds_rate"}
    for name, path in (("create_vendor", ("product", "entity_roles")), ("kit_prepaid_issuer", ("instrument_roles",))):
        schema = at(name, *path)
        assert control_of(schema) == "map"
        selector = schema["additionalProperties"]
        # A role selector is a choice of selector kind followed by its picker.
        assert control_of(selector) == "group"
        assert set(selector["properties"]) == {"agent_id", "product_id", "local"}
        (choice,) = selector["x-choice"]
        assert choice.get("required") is True
        assert {key for option in choice["options"] for key in option["keys"]} == {"agent_id", "product_id", "local"}
        assert selector["properties"]["agent_id"]["x-ref"]["kind"] == "vendor"
        assert selector["properties"]["product_id"]["x-ref"]["kind"] == "product"
        assert selector["properties"]["local"]["type"] == "boolean"
    selector = at("kit_channel", "destination_selector")
    assert control_of(selector) == "group" and selector["x-choice"]

    # A map whose keys are fixed shows one field per key: the outgoing ids of a channel.
    outgoing = at("kit_channel", "outgoing_intent_ids")
    assert control_of(outgoing) == "group"
    assert set(outgoing["properties"]) == {"Spend", "Return", "Spend-Authorization", "Spend-Clearing",
                                           "Return-Authorization", "Return-Clearing"}

    # An optional group is added and removed as a whole: a hop's fee.
    for hop in ("acquirer", "scheme", "processor"):
        hop_schema = at("kit_four_party_card_path", hop)
        assert control_of(hop_schema["properties"]["fee"]) == "group"
        assert "fee" not in (hop_schema.get("required") or [])


# ----------------------------------------------------------- C27: references


#: Arguments of the five forms that name an existing party, with the kind of
#: entry the spec says the picker offers (§Editor UI) and, for a product
#: picker, the classes the argument accepts (§Operation catalog class rules).
EXPECTED_REFERENCES: dict[str, dict[str, tuple[str, Optional[set[str]]]]] = {
    "create_vendor": {
        "region_id": ("region", None),
        "product.pipeline_profile_id": ("profile", None),
        "product.entity_roles.{}.agent_id": ("vendor", None),
        "product.entity_roles.{}.product_id": ("product", None),
        "product.default_product_role": ("role", None),
        "product.balance_container_ref": ("container", None),
        "product.value_container_balances.[].container_ref": ("container", None),
        "product.claims.[].custodian_role": ("role", None),
        "product.settlement_claim_ref.custodian_role": ("role", None),
        "product.fee_claim_ref.custodian_role": ("role", None),
    },
    "create_pop": {
        "region_id": ("region", None),
        "own_funds.custodian_product.vendor_id": ("vendor", None),
        "own_funds.custodian_product.product_id": ("product", {CUSTODIAN}),
        "product_links.[].vendor_id": ("vendor", None),
        "product_links.[].product_id": ("product", None),
        "channel_links.[].vendor_id": ("vendor", None),
        "channel_links.[].product_id": ("product", {CHANNEL}),
    },
    "kit_prepaid_issuer": {
        "funding_rail_product.vendor_id": ("vendor", None),
        "funding_rail_product.product_id": ("product", None),
        "correspondent_product.vendor_id": ("vendor", None),
        "correspondent_product.product_id": ("product", {CUSTODIAN}),
        "instrument_roles.{}.agent_id": ("vendor", None),
        "instrument_roles.{}.product_id": ("product", None),
    },
    "kit_channel": {
        "destination_role": ("role", None),
        "destination_selector.agent_id": ("vendor", None),
        "destination_selector.product_id": ("product", None),
    },
    "kit_four_party_card_path": {
        "instrument_profile_id": ("profile", None),
        "acquirer.fee.payer_role": ("role", None),
        "scheme.fee.payer_role": ("role", None),
        "processor.fee.payer_role": ("role", None),
    },
}

#: Field names that, in chapter 40, name a vendor, product, Pop, profile,
#: calendar, region, role, intent, fee, demand, container or ledger. A string
#: under such a name is a picker (an existing entry) or a new id; never free text.
PARTY_NAME = re.compile(
    r"^(vendor_id|product_id|pop_id|agent_id|region_id|calendar_id|pipeline_profile_id"
    r"|instrument_profile_id|holder_id|fee_id|settlement_demand_id|trigger_id"
    r"|.*_role|.*container_ref|.*ledger_ref|.*intent_id)$")


def dotted(path: tuple[Any, ...]) -> str:
    return ".".join(str(part) for part in path)


@pytest.mark.parametrize("name", C27_FORMS)
def test_c27_an_argument_that_names_an_existing_party_publishes_its_reference_kind(
        default_session: tuple[str, dict[str, Any], dict[str, Any]], name: str) -> None:
    _, _, cat = default_session
    references = cat["helpers"]["references"]
    nodes = {dotted(path): (schema, control) for path, schema, control in walk(entry_of(cat, name)["arguments"])}

    for path, (kind, classes) in EXPECTED_REFERENCES[name].items():
        assert path in nodes, f"{name}.{path}: the catalog has no such argument"
        schema, control = nodes[path]
        assert control == "picker", f"{name}.{path} names an existing {kind} and is a {control} field"
        mark = schema["x-ref"]
        assert mark["kind"] == kind, f"{name}.{path}: kind {mark['kind']!r}, expected {kind!r}"
        if classes is not None:
            assert set(mark.get("classes") or []) == classes, (
                f"{name}.{path}: the picker offers classes {mark.get('classes')}, the argument accepts {classes}")

    for path, (schema, control) in nodes.items():
        leaf = path.split(".")[-1]
        if control == "picker":
            mark = schema["x-ref"]
            assert mark["kind"] in references, f"{name}.{path}: no helper entries of kind {mark['kind']!r}"
            assert set(mark) - REF_OPTION_KEYS <= SCOPE_KEYS, f"{name}.{path}: unknown x-ref keys in {mark}"
            if "classes" in mark:
                assert mark["kind"] == "product" and set(mark["classes"]) <= set(PRODUCT_CLASSES)
        elif schema.get("type") == "string" and "enum" not in schema and PARTY_NAME.match(leaf):
            assert "x-new-id" in schema, (
                f"{name}.{path} names a party and is free text: neither a picker nor a new id")
        if leaf == "[]" and path.split(".")[-2:-1] == ["trigger_ids"]:
            assert control == "picker", f"{name}.{path}: a trigger is an intent, fee or demand of the draft"

    # An argument that creates a new id stays a text field.
    arguments = entry_of(cat, name)["arguments"]["properties"]
    new_ids = {"create_vendor": [("vendor_id",), ("product", "product_id")], "create_pop": [("pop_id",)],
               "kit_prepaid_issuer": [("vendor_id",), ("product_id",), ("pipeline_profile_id",)],
               "kit_channel": [("vendor_id",), ("product_id",), ("pipeline_profile_id",)],
               "kit_four_party_card_path": [(hop, key) for hop in ("channel", "acquirer", "scheme", "processor")
                                            for key in ("vendor_id", "product_id", "pipeline_profile_id")]}[name]
    for path_parts in new_ids:
        schema = arguments[path_parts[0]]
        for part in path_parts[1:]:
            schema = schema["properties"][part]
        assert control_of(schema) == "text" and "x-ref" not in schema and schema.get("x-new-id"), (
            f"{name}.{'.'.join(path_parts)} creates a new id and stays a text field")


def test_c27_the_helpers_hold_the_entries_of_the_draft(
        default_session: tuple[str, dict[str, Any], dict[str, Any]]) -> None:
    _, doc, cat = default_session
    refs = cat["helpers"]["references"]
    for kind, entries in refs.items():
        for e in entries:
            assert isinstance(e["id"], str) and e["id"] and isinstance(e["label"], str) and e["label"], (kind, e)

    def ids(kind: str) -> set[str]:
        return {e["id"] for e in refs[kind]}

    assert ids("vendor") == {v["vendor_id"] for v in vendors(doc)}
    assert {(e["id"], e["vendor"], e["product_class"]) for e in refs["product"]} == {
        (p["product_id"], v["vendor_id"], p["product_class"]) for v, p in products(doc)}
    assert {e["id"] for e in refs["product"] if e.get("instrument")} == {
        p["product_id"] for _, p in products(doc) if p.get("balance_container_ref")}
    assert ids("pop") == {p["pop_id"] for p in pops(doc)}
    profiles = doc["pipeline"]["pipeline_profiles"]
    assert ids("profile") == {p["pipeline_profile_id"] for p in profiles}
    assert ids("region") == {r["region_id"] for r in doc.get("regions") or []}
    assert ids("calendar") == {c["calendar_id"] for c in doc.get("calendars") or []}
    assert {(e["product"], e["id"]) for e in refs["role"]} == {
        (p["product_id"], role) for _, p in products(doc) for role in roles_of(p)}
    assert {(e["profile"], e["id"]) for e in refs["intent"]} == {
        (p["pipeline_profile_id"], i["intent_id"]) for p in profiles for i in p.get("transaction_intents") or []}
    assert {(e["profile"], e["id"]) for e in refs["fee"]} == {
        (p["pipeline_profile_id"], f["fee_id"]) for p in profiles
        for seq in p.get("fee_sequences") or [] for f in seq.get("fees") or []}
    assert {(e["profile"], e["id"]) for e in refs["demand"]} == {
        (p["pipeline_profile_id"], d["settlement_demand_id"]) for p in profiles
        for seq in p.get("settlement_demand_sequences") or [] for d in seq.get("settlement_demands") or []}
    assert {(e["profile"], e["id"]) for e in refs["container"]} == {
        (p["pipeline_profile_id"], c["container_ref"]) for p in profiles
        for c in p.get("value_container_construction") or []}
    assert {(e["profile"], e["id"]) for e in refs["ledger"]} == {
        (p["pipeline_profile_id"], l["ledger_ref"]) for p in profiles
        for l in p.get("ledger_construction") or []}
    # The context roles a destination or a payer may name.
    context = {e["id"] for e in refs["context_role"]}
    assert {"ctx.instrument", "ctx.upstream", "ctx.origin", "ctx.pop"} <= context


def test_c27_the_entries_follow_the_draft(client: TestClient,
                                          default_session: tuple[str, dict[str, Any], dict[str, Any]]) -> None:
    """A party a confirmed batch creates is offered by the next catalog."""
    session_id, _, cat = default_session
    before = {kind: {e["id"] for e in entries} for kind, entries in cat["helpers"]["references"].items()}
    body = preview(client, session_id,
                   op("create_calendar", calendar_id="rv_calendar", weekend_profile="sat_sun"),
                   op("create_region", region_id="rv_region", calendar_id="rv_calendar", label="Review region"))
    confirm(client, session_id, body["preview_id"])
    after = {kind: {e["id"] for e in entries}
             for kind, entries in catalog(client, session_id)["helpers"]["references"].items()}
    assert after["calendar"] - before["calendar"] == {"rv_calendar"}
    assert after["region"] - before["region"] == {"rv_region"}
    # The session's own catalog is not the blank one: another session does not see them.
    other = open_session(client, DEFAULT)
    assert "rv_region" not in {e["id"] for e in catalog(client, other["session_id"])["helpers"]["references"]["region"]}


def test_c27_a_product_picker_offers_only_the_classes_its_argument_accepts(
        default_session: tuple[str, dict[str, Any], dict[str, Any]]) -> None:
    _, doc, cat = default_session
    class_of = {p["product_id"]: p["product_class"] for _, p in products(doc)}

    form = Form(entry_of(cat, "create_pop"), cat["helpers"])
    properties = entry_of(cat, "create_pop")["arguments"]["properties"]
    custodian = properties["own_funds"]["properties"]["custodian_product"]
    chain = [((), entry_of(cat, "create_pop")["arguments"]), (("own_funds",), properties["own_funds"]),
             (("own_funds", "custodian_product"), custodian)]
    offered = form.offered(custodian["properties"]["product_id"]["x-ref"], chain)
    assert offered and {class_of[i] for i in offered} == {CUSTODIAN}
    assert set(offered) == {i for i, c in class_of.items() if c == CUSTODIAN}

    channel_row = properties["channel_links"]["items"]
    chain = [((), entry_of(cat, "create_pop")["arguments"]), (("channel_links", 0), channel_row)]
    offered = form.offered(channel_row["properties"]["product_id"]["x-ref"], chain)
    assert set(offered) == {i for i, c in class_of.items() if c == CHANNEL}

    link_row = properties["product_links"]["items"]
    chain = [((), entry_of(cat, "create_pop")["arguments"]), (("product_links", 0), link_row)]
    offered = form.offered(link_row["properties"]["product_id"]["x-ref"], chain)
    instruments = {p["product_id"] for _, p in products(doc) if p.get("balance_container_ref")}
    assert instruments <= set(offered)
    assert not {class_of[i] for i in offered} & {CHANNEL, CUSTODIAN, "SinkProduct"}, (
        "a product link names an instrument; a channel, a sink or a custodian is not offered")

    issuer = entry_of(cat, "kit_prepaid_issuer")["arguments"]
    correspondent = issuer["properties"]["correspondent_product"]
    form = Form(entry_of(cat, "kit_prepaid_issuer"), cat["helpers"])
    offered = form.offered(correspondent["properties"]["product_id"]["x-ref"],
                           [((), issuer), (("correspondent_product",), correspondent)])
    assert set(offered) == {i for i, c in class_of.items() if c == CUSTODIAN}


# ---------------------------------------------------- C27: required and money


def money_fact_rows() -> set[str]:
    """The first column of the table in spec 97 §Money facts."""
    text = SPEC_97.read_text(encoding="utf-8")
    section = text.split("### Money facts the editor must be able to name", 1)[1].split("\n---", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("|")]
    names = {row.split("|")[1].strip() for row in rows[2:]}
    assert "Load" in names and "Scheme settlement container" in names
    return names


def test_c27_required_fields_are_marked(default_session: tuple[str, dict[str, Any], dict[str, Any]]) -> None:
    _, _, cat = default_session
    vendor = entry_of(cat, "create_vendor")["arguments"]
    # §Vendors and products: create_vendor takes the vendor fields and the first product.
    assert {"vendor_id", "product"} <= set(vendor["required"])
    product = vendor["properties"]["product"]
    assert {"product_id", "product_class"} <= set(product["required"])
    fields = product["properties"]

    def required_for(field: str, **values: Any) -> bool:
        """Is the field marked required while the product holds these values?"""
        if field in (product.get("required") or []):
            return True
        mark = fields[field].get("x-required")
        if mark is True:
            return True
        if not isinstance(mark, dict):
            return False
        for name, wanted in mark.items():
            value = values.get(name, MISSING)
            if wanted is True and is_empty(value):
                return False
            if wanted is False and not is_empty(value):
                return False
            if isinstance(wanted, list) and value not in wanted:
                return False
        return True

    # The class table of §Vendors and products.
    for field in ("accepted_instrument_classes", "message_pattern", "served_needs", "coding_table"):
        assert required_for(field, product_class=CHANNEL), f"{field} is required on a {CHANNEL}"
        assert not required_for(field, product_class="SinkProduct")
    assert fields["coding_table"]["properties"]["default"].get("x-required") is True
    assert required_for("capture_delay_days", product_class=CHANNEL, message_pattern="dual_message")
    assert not required_for("capture_delay_days", product_class=CHANNEL, message_pattern="single_message")
    assert required_for("pipeline_profile_id", product_class=CUSTODIAN)
    for field in ("claims", "settlement_claim_ref", "fee_claim_ref"):
        assert required_for(field, product_class=PREPAID, balance_container_ref="some_container"), field
        assert not required_for(field, product_class=PREPAID)
    roles = fields["entity_roles"]["properties"]
    for role in ("funding_rail_product", "correspondent_product"):
        assert role in roles and roles[role].get("x-required"), f"{role} is required with a balance container"

    pop = entry_of(cat, "create_pop")["arguments"]
    assert {"pop_id", "pop_count", "daily_onboard", "daily_active", "daily_transact_amount",
            "own_funds", "spending_needs"} <= set(pop["required"])
    own_funds = pop["properties"]["own_funds"]
    assert {"opening_amount", "daily_income"} <= set(own_funds["required"])
    assert own_funds["properties"]["cash_share"].get("x-required") == {"custodian_product": True}
    need = pop["properties"]["spending_needs"]["items"]
    assert {"geography", "category", "presence", "share", "avg_ticket"} <= set(need["required"])

    for name in ("kit_prepaid_issuer", "kit_channel"):
        assert {"vendor_id", "product_id", "pipeline_profile_id"} <= set(entry_of(cat, name)["arguments"]["required"])
    channel = entry_of(cat, "kit_channel")["arguments"]
    assert {"accepted_instrument_classes", "message_pattern", "served_needs", "coding_table"} <= set(channel["required"])
    assert channel["properties"]["capture_delay_days"]["x-required"] == {"message_pattern": ["dual_message"]}
    four = entry_of(cat, "kit_four_party_card_path")["arguments"]
    assert {"channel", "acquirer", "scheme", "processor"} <= set(four["required"])


def test_c27_required_money_facts_are_marked_and_name_a_row_of_the_money_table(
        default_session: tuple[str, dict[str, Any], dict[str, Any]]) -> None:
    _, _, cat = default_session
    rows = money_fact_rows()
    facts: dict[str, dict[str, dict[str, Any]]] = {}
    for name in C27_FORMS:
        facts[name] = {}
        for path, schema, _ in walk(entry_of(cat, name)["arguments"]):
            mark = schema.get("x-money-fact")
            if mark is None:
                continue
            facts[name][dotted(path)] = mark
            assert mark["amount"] in rows, f"{name}.{dotted(path)}: {mark['amount']!r} is no row of §Money facts"
            assert mark["required"] in ("always", "conditional")
            if mark["required"] == "conditional":
                # A fact required only in some cases carries that condition.
                assert isinstance(mark.get("condition"), str) and mark["condition"].strip()

    def always(name: str) -> set[str]:
        return {path for path, mark in facts[name].items() if mark["required"] == "always"}

    # A prepaid issuer opens customer-funds cash and two claims at its correspondent.
    assert {"customer_funds_cash_opening_amount", "settlement_claim_opening_amount",
            "fee_claim_opening_amount", "correspondent_product"} <= always("kit_prepaid_issuer")
    # §Settlement in the four-party kit: scheme.settlement_opening_amount is a required money fact.
    assert "scheme.settlement_opening_amount" in always("kit_four_party_card_path")
    assert facts["kit_four_party_card_path"]["scheme.settlement_opening_amount"]["amount"] == "Scheme settlement container"
    # The receipt opening of a sink with a fee carries that condition.
    for hop in ("acquirer", "processor"):
        mark = facts["kit_four_party_card_path"][f"{hop}.receipt_opening_amount"]
        assert mark["required"] == "conditional" and "fee" in mark["condition"]
    # A fee's payer is a money fact of every hop that charges one.
    for hop in ("acquirer", "scheme", "processor"):
        assert f"{hop}.fee.payer_role" in facts["kit_four_party_card_path"]
    # Forms that open no money carry no money fact.
    assert not facts["create_vendor"] and not always("kit_channel")


@pytest.mark.parametrize("name", ["kit_prepaid_issuer", "kit_four_party_card_path"])
def test_c27_a_marked_money_fact_left_out_is_refused_by_the_kit_and_named(
        client: TestClient, default_session: tuple[str, dict[str, Any], dict[str, Any]], name: str) -> None:
    """The mark is a hint that tells the truth: the kit refuses each omitted
    `always` fact with its missing-fact reason, and 0 is a value."""
    session_id, doc, cat = default_session
    form, args = build_form(cat, name, doc)
    always = [path for path, why in form.marked.items() if why == "money fact"]
    assert always, f"{name} marks no required money fact"
    for path in always:
        without = copy.deepcopy(args)
        holder = without
        parts = path.split(".")
        for part in parts[:-1]:
            holder = holder[part]
        del holder[parts[-1]]
        refused = refusal(client, session_id, op(name, **without))
        named = str(refused.get("message", "")) + " " + str(refused.get("details", ""))
        assert parts[-1] in named, f"{name}: the refusal for the omitted {path} does not name it: {refused}"
        assert "money" in refused["reason"] or "missing" in refused["reason"], refused["reason"]
    state = get_state(client, session_id)
    assert state["revision"] == 0 and not state["dirty"]


# ------------------------------------------------------------ C27: previews


@pytest.mark.parametrize("name", C27_FORMS)
def test_c27_a_form_filled_from_the_catalog_previews_with_parties_from_the_pickers(
        client: TestClient, default_session: tuple[str, dict[str, Any], dict[str, Any]], name: str) -> None:
    session_id, doc, cat = default_session
    before = text_of(get_state(client, session_id))
    form, args = build_form(cat, name, doc)
    assert_picked_from_offered(form, {"rv_shop_vendor", "rv_shop_channel"})

    body = preview(client, session_id, op(name, **args))
    assert body["operations"] == [op(name, **args)]
    # The form was complete: the loader accepts what the batch leaves.
    assert body["valid"] is True, error_codes(body["validation"])
    assert body["route_mismatches"] == []
    after = body["document"]["parsed"]

    if name == "create_vendor":
        found = find_product(after, args["product"]["product_id"])
        assert found is not None and found[0]["vendor_id"] == args["vendor_id"]
        assert found[1]["product_class"] == CHANNEL
        assert found[1]["coding_table"]["travel"]["threeds_rate"] == 0.5
        shipped = next(p for _, p in products(doc) if p["product_class"] == CHANNEL)
        assert found[1]["pipeline_profile_id"] == shipped["pipeline_profile_id"]
        assert set(roles_of(found[1])) == set(roles_of(shipped))
        assert {"agent_id": "rv_shop_vendor"} in roles_of(found[1]).values()
    elif name == "create_pop":
        pop = find_pop(after, args["pop_id"])
        assert pop is not None and len(pop["spending_needs"]) == 2
        custodian_id = args["own_funds"]["custodian_product"]["product_id"]
        assert find_product(doc, custodian_id)[1]["product_class"] == CUSTODIAN
        assert pop["own_funds"]["custodian_product"]["product_id"] == custodian_id
        assert find_product(doc, args["product_links"][0]["product_id"])[1].get("balance_container_ref")
        assert find_product(doc, args["channel_links"][0]["product_id"])[1]["product_class"] == CHANNEL
    elif name == "kit_prepaid_issuer":
        found = find_product(after, args["product_id"])
        assert found is not None and found[1]["product_class"] == PREPAID
        assert roles_of(found[1])["funding_rail_product"]["product_id"] in funding_rails(doc)
        assert body["money_facts"], "a kit that opens money names it in the preview"
    elif name == "kit_channel":
        found = find_product(after, args["product_id"])
        assert found is not None and found[1]["product_class"] == CHANNEL
        assert found[1]["message_pattern"] == "dual_message" and found[1]["capture_delay_days"] == 2
    else:
        for hop in ("channel", "acquirer", "scheme", "processor"):
            assert find_product(after, args[hop]["product_id"]) is not None, hop
        assert "fee" in args["processor"] and "fee" not in args["acquirer"]
        assert form.marked.get("processor.receipt_opening_amount") == "x-required", (
            "the receipt opening is marked required once the hop has a fee")
        assert "acquirer.receipt_opening_amount" not in form.marked
        amounts = {fact["amount"] for fact in body["money_facts"]}
        assert "Scheme settlement container" in amounts and "Fee" in amounts

    # A preview changes nothing.
    assert text_of(get_state(client, session_id)) == before


@pytest.mark.parametrize("product_class", PRODUCT_CLASSES)
def test_c27_create_vendor_previews_for_every_class_from_the_marked_fields_alone(
        client: TestClient, default_session: tuple[str, dict[str, Any], dict[str, Any]], product_class: str) -> None:
    """The fields the catalog marks for a class are the fields the operation
    asks for: a form that fills only those is not refused."""
    session_id, doc, cat = default_session
    bound = {p["product_class"]: p.get("pipeline_profile_id") for _, p in products(doc)}
    answers: dict[str, Any] = {"product.product_class": product_class}
    if product_class == CHANNEL:
        answers["product.message_pattern"] = "single_message"
    marks = entry_of(cat, "create_vendor")["arguments"]["properties"]["product"]["properties"]
    if product_class in marks["pipeline_profile_id"]["x-required"]["product_class"] and bound.get(product_class):
        # Among the offered profiles, the one a product of this class already binds.
        answers["product.pipeline_profile_id"] = lambda entries: next(
            e["id"] for e in entries if e["id"] == bound[product_class])
    form, args = build_form(cat, "create_vendor", doc, answers)
    if "pipeline_profile_id" in args["product"]:
        # Marked required for this class: taken from the offered profiles.
        assert_picked_from_offered(form)
        assert args["product"]["pipeline_profile_id"] in {e["id"] for e in cat["helpers"]["references"]["profile"]}
    body = preview(client, session_id, op("create_vendor", **args))
    found = find_product(body["document"]["parsed"], args["product"]["product_id"])
    assert found is not None and found[1]["product_class"] == product_class
    if product_class == CHANNEL:
        assert "capture_delay_days" not in args["product"], "not asked for on a single_message channel"
        assert {"accepted_instrument_classes", "message_pattern", "served_needs", "coding_table"} <= set(args["product"])


def test_c27_an_instrument_with_a_balance_container_previews_from_the_marked_fields(
        client: TestClient, default_session: tuple[str, dict[str, Any], dict[str, Any]]) -> None:
    """The deepest form of the five: `create_vendor` whose first product is an
    instrument that holds balances. The author answers the class, the profile
    and the balance container; the catalog marks the rest of what the
    operation asks for (class table, `RetailPayment-Card-Prepaid`), and each
    marked field left out is refused by name."""
    session_id, doc, cat = default_session
    instruments = {p["product_id"] for _, p in products(doc) if p.get("balance_container_ref")}
    rails = funding_rails(doc)
    answers = {
        "product.product_class": PREPAID,
        "product.pipeline_profile_id": lambda entries: next(e["id"] for e in entries if instruments & set(e["product"])),
        "product.balance_container_ref": MISSING,  # the first offered: a {ctx.holder} container of that profile
        "product.entity_roles.funding_rail_product?": "product",
        "product.entity_roles.funding_rail_product.product_id":
            lambda entries: next(e["id"] for e in entries if e["id"] in rails),
        "product.entity_roles.correspondent_product?": "product",
        "product.entity_roles.correspondent_product.product_id":
            lambda entries: next(e["id"] for e in entries if e["product_class"] == CUSTODIAN),
        "product.claims[#]": 2,
        "product.claims[0].claim_ref": "rv_settlement", "product.claims[0].custodian_role": "correspondent_product",
        "product.claims[1].claim_ref": "rv_fees", "product.claims[1].custodian_role": "correspondent_product",
        "product.settlement_claim_ref.custodian_role": "correspondent_product",
        "product.settlement_claim_ref.claim_ref": "rv_settlement",
        "product.fee_claim_ref.custodian_role": "correspondent_product",
        "product.fee_claim_ref.claim_ref": "rv_fees",
    }
    form = Form(entry_of(cat, "create_vendor"), cat["helpers"], answers)
    args = form.build()
    assert_picked_from_offered(form)
    picks = {name: (value, ids) for name, value, ids in form.picks}
    # The balance container offered is context-scoped and belongs to the chosen profile.
    container, offered = picks["product.balance_container_ref"]
    assert container in {p["balance_container_ref"] for _, p in products(doc) if p.get("balance_container_ref")}
    assert offered == [container] or set(offered) <= {
        c["container_ref"] for c in profile(doc, args["product"]["pipeline_profile_id"])["value_container_construction"]
        if "{ctx.holder}" in c["path_pattern"]}
    # A role named on the product this call creates is offered from the keys typed in entity_roles.
    assert picks["product.claims[0].custodian_role"][1] == ["funding_rail_product", "correspondent_product"]

    marked_with_balance = {"product.claims", "product.settlement_claim_ref", "product.fee_claim_ref",
                           "product.entity_roles.funding_rail_product", "product.entity_roles.correspondent_product"}
    assert marked_with_balance <= set(form.marked), sorted(form.marked)

    body = preview(client, session_id, op("create_vendor", **args))
    created = find_product(body["document"]["parsed"], args["product"]["product_id"])[1]
    assert created["balance_container_ref"] == container
    assert created["settlement_claim_ref"] == {"custodian_role": "correspondent_product", "claim_ref": "rv_settlement"}
    # What the loader still reports is what the operation says a companion supplies
    # (opening rows, the roles the routes read): no field of this form.
    codes = set(error_codes(body["validation"]))
    assert not codes & {"E_FUNDING_RAIL_UNBOUND", "E_CORRESPONDENT_UNBOUND", "E_CLAIM_REF_INVALID",
                        "E_CLAIM_CUSTODIAN_INVALID", "E_BALANCE_CONTAINER_INVALID"}, codes

    for path in sorted(marked_with_balance):
        without = copy.deepcopy(args)
        holder = without
        parts = path.split(".")
        for part in parts[:-1]:
            holder = holder[part]
        del holder[parts[-1]]
        refused = refusal(client, session_id, op("create_vendor", **without))
        named = str(refused.get("message", "")) + " " + str(refused.get("details", ""))
        assert parts[-1] in named, f"the refusal for the omitted {path} does not name it: {refused}"


def test_c27_a_role_selector_is_a_choice_of_kind_followed_by_its_picker(
        client: TestClient, default_session: tuple[str, dict[str, Any], dict[str, Any]]) -> None:
    """A channel that forwards to an existing product through a new role: the
    selector kind is chosen, then the product is picked."""
    session_id, doc, cat = default_session
    acquirers = {roles_of(p)[role]["product_id"]
                 for _, p in products(doc) if p["product_class"] == CHANNEL
                 for role in roles_of(p) if "product_id" in roles_of(p)[role]
                 and roles_of(p)[role]["product_id"] != p["product_id"]}
    assert acquirers, "the shipped channel forwards to a product"
    answers = {**channel_answers(), "destination_role": "rv_next_hop",
               "destination_selector?": "product",
               "destination_selector.product_id": lambda entries: next(e["id"] for e in entries if e["id"] in acquirers)}
    form = Form(entry_of(cat, "kit_channel"), cat["helpers"], answers)
    args = form.build()
    assert set(args["destination_selector"]) == {"product_id"}
    picks = {name: (value, ids) for name, value, ids in form.picks}
    value, ids = picks["destination_selector.product_id"]
    assert value in ids and value in acquirers
    body = preview(client, session_id, op("kit_channel", **args))
    assert body["valid"] is True, error_codes(body["validation"])
    new_channel = find_product(body["document"]["parsed"], args["product_id"])[1]
    assert roles_of(new_channel)["rv_next_hop"] == {"product_id": value}


def test_c27_candidates_a_kit_asks_for_fit_the_field_the_refusal_names(
        client: TestClient, default_session: tuple[str, dict[str, Any], dict[str, Any]]) -> None:
    """"When a kit asks the author to choose among candidates, the form offers
    those candidates": the refusal names the form field and each candidate is
    a value that field takes."""
    session_id, doc, _ = default_session
    # A role the shipped routes read from the instrument, bound alike by the shipped instruments.
    read = sorted({dest["destination_role"].split(".", 2)[2]
                   for prof in doc["pipeline"]["pipeline_profiles"] for intent in prof.get("transaction_intents") or []
                   for dest in intent.get("destinations") or []
                   if dest["destination_role"].startswith("ctx.instrument.")})
    instruments = [(v, p) for v, p in products(doc) if p.get("balance_container_ref")]
    # Not the two roles chapter 40 requires of an instrument: the kit binds those itself.
    role = next(r for r in read if r not in ("funding_rail_product", "correspondent_product")
                and len({str(roles_of(p).get(r)) for _, p in instruments}) == 1)
    selector = roles_of(instruments[0][1])[role]
    target_vendor, target = find_product(doc, selector["product_id"])
    # One instrument now reads that role from a copy of the party: two distinct selectors.
    vendor, product = instruments[-1]
    other = {"product_id": "rv_copy_product"}
    rebound = confirm(client, session_id, preview(
        client, session_id,
        op("clone_vendor", vendor_id=target_vendor["vendor_id"], new_vendor_id="rv_copy_vendor",
           product_id_map={target["product_id"]: "rv_copy_product"}),
        op("set_role_binding", vendor_id=vendor["vendor_id"], product_id=product["product_id"],
           role=role, selector=other))["preview_id"])
    assert rebound["valid"] is True, error_codes(rebound["validation"])

    cat = catalog(client, session_id)
    form, args = build_form(cat, "kit_prepaid_issuer", doc_of(rebound))
    assert "instrument_roles" not in args
    refused = refusal(client, session_id, op("kit_prepaid_issuer", **args))
    assert refused["reason"] == "missing_argument"
    path = f"instrument_roles.{role}"
    assert path in refused["details"]["missing"]
    candidates = refused["details"]["candidates"][path]
    assert len(candidates) == 2 and selector in candidates and other in candidates

    # The path is a field of the form: a row of the instrument_roles map, keyed by the role.
    roles_map = entry_of(cat, "kit_prepaid_issuer")["arguments"]["properties"]["instrument_roles"]
    assert control_of(roles_map) == "map"
    value_shape = roles_map["additionalProperties"]
    (choice,) = value_shape["x-choice"]
    for candidate in candidates:
        # Each candidate is one option of the selector choice, with ids the pickers offer.
        assert any(set(option["keys"]) <= set(candidate) <= set(option["keys"]) | set(option.get("with") or [])
                   for option in choice["options"]), candidate
        for key, value in candidate.items():
            mark = value_shape["properties"][key].get("x-ref")
            if mark:
                assert value in {e["id"] for e in cat["helpers"]["references"][mark["kind"]]}
        # Sent as that argument, the preview goes through.
        body = preview(client, session_id, op("kit_prepaid_issuer", **args, instrument_roles={role: candidate}))
        new_issuer = find_product(body["document"]["parsed"], args["product_id"])[1]
        assert roles_of(new_issuer)[role] == candidate


# ===================================================================== C28


def linked_last_products(doc: dict[str, Any], links: tuple[str, ...] = ("product_links", "channel_links")
                         ) -> list[tuple[str, str]]:
    """Products a Pop links to (an instrument it holds, a channel it spends
    at) that are their vendor's only product."""
    linked = {(link["vendor_id"], link["product_id"])
              for pop in pops(doc) for key in links for link in pop.get(key) or []}
    return [(v["vendor_id"], p["product_id"]) for v, p in products(doc)
            if (v["vendor_id"], p["product_id"]) in linked and len(v["products"]) == 1]


def test_c28_deleting_a_linked_last_product_offers_cascade_alone_with_the_reason(client: TestClient) -> None:
    state = open_session(client, DEFAULT)
    session_id, doc = state["session_id"], doc_of(state)
    # Unchanged: the session document is the shipped file.
    assert doc == yaml.safe_load(DEFAULT_WORLD.read_text(encoding="utf-8"))
    targets = linked_last_products(doc)
    assert linked_last_products(doc, ("product_links",)) and linked_last_products(doc, ("channel_links",)), (
        "the default world links its Pop to instruments and to a channel, each its vendor's only product")

    for vendor_id, product_id in targets:
        refused = refusal(client, session_id, op("delete_product", vendor_id=vendor_id, product_id=product_id))
        details = refused["details"]
        # The refusal lists every reference; the Pop link is among them.
        paths = " ".join(ref["path"] for ref in details["references"])
        assert details["references"] and product_id in paths
        assert any(ref["kind"] in ("product_link", "channel_link") for ref in details["references"])
        # It offers cascade, and shows rebind and remove_dependents as unavailable with the reason.
        assert "cascade" in details["choices"]
        assert "rebind" not in details["choices"] and "remove_dependents" not in details["choices"]
        for path in ("rebind", "remove_dependents"):
            reason = details["unavailable"][path]
            assert isinstance(reason, str) and reason.strip()
            assert vendor_id in reason and "product" in reason, (
                f"the reason says the vendor would keep no product: {reason!r}")
        assert "cascade" not in details["unavailable"]
        # The cascade choice says that it also deletes the vendor.
        assert {"kind": "vendor", "vendor_id": vendor_id} in details["also_deletes"]

        # A path shown as unavailable is refused when asked for, and offers cascade again.
        for path, extra in (("remove_dependents", {}), ("rebind", {"rebind_map": {}})):
            again = refusal(client, session_id, op("delete_product", vendor_id=vendor_id, product_id=product_id,
                                                   on_reference=path, **extra))
            assert "cascade" in again["details"]["choices"]
            assert path in again["details"]["unavailable"]
    assert text_of(get_state(client, session_id)) == text_of(state)


def test_c28_the_cascade_preview_lists_the_vendor_confirm_removes_both_and_undo_restores_both(
        client: TestClient) -> None:
    state = open_session(client, DEFAULT)
    session_id, doc = state["session_id"], doc_of(state)
    vendor_id, product_id = linked_last_products(doc, ("product_links",))[0]
    links_before = [(p["pop_id"], link) for p in pops(doc) for link in p["product_links"]
                    if link["product_id"] == product_id]
    rows_before = opening_rows(doc, product_id)
    assert links_before

    body = preview(client, session_id, op("delete_product", vendor_id=vendor_id, product_id=product_id,
                                          on_reference="cascade"))
    # The preview lists every entity the cascade will remove: the product, its vendor, the link.
    removed = {(item["kind"], item["id"]) for item in body["removed"]}
    assert ("vendor", vendor_id) in removed
    assert any(kind == "product" and product_id in ident for kind, ident in removed)
    assert any(kind == "product_link" and product_id in ident for kind, ident in removed)
    assert len([i for i in body["removed"] if i["kind"] == "deposit_opening"]) == len(rows_before)
    assert f"vendor:{vendor_id}" in body["graph_diff"]["nodes_removed"]
    # A preview removes nothing.
    assert find_product(doc_of(get_state(client, session_id)), product_id) is not None

    applied = confirm(client, session_id, body["preview_id"])
    after = doc_of(applied)
    assert find_product(after, product_id) is None
    assert vendor_id not in {v["vendor_id"] for v in vendors(after)}
    assert not [link for p in pops(after) for link in p["product_links"] if link["product_id"] == product_id]
    assert opening_rows(after, product_id) == []
    # The references to the vendor were settled by the cascade: the loader accepts the result.
    assert applied["valid"] is True, error_codes(applied["validation"])
    load_config_from_string(export(client, session_id))

    restored = undo(client, session_id)
    assert text_of(restored) == text_of(state)
    back = doc_of(restored)
    assert find_product(back, product_id) is not None
    assert vendor_id in {v["vendor_id"] for v in vendors(back)}
    assert [(p["pop_id"], link) for p in pops(back) for link in p["product_links"]
            if link["product_id"] == product_id] == links_before
    assert opening_rows(back, product_id) == rows_before
    assert restored["valid"] is True


def test_c28_the_cascade_of_a_linked_channel_removes_its_vendor_and_undo_restores_both(client: TestClient) -> None:
    state = open_session(client, DEFAULT)
    session_id, doc = state["session_id"], doc_of(state)
    vendor_id, product_id = linked_last_products(doc, ("channel_links",))[0]
    body = preview(client, session_id, op("delete_product", vendor_id=vendor_id, product_id=product_id,
                                          on_reference="cascade"))
    removed = {(item["kind"], item["id"]) for item in body["removed"]}
    assert ("vendor", vendor_id) in removed
    assert any(kind == "channel_link" and product_id in ident for kind, ident in removed)
    after = doc_of(confirm(client, session_id, body["preview_id"]))
    assert find_product(after, product_id) is None and vendor_id not in {v["vendor_id"] for v in vendors(after)}
    assert not [link for p in pops(after) for link in p.get("channel_links") or [] if link["product_id"] == product_id]
    restored = undo(client, session_id)
    assert text_of(restored) == text_of(state)
    assert find_product(doc_of(restored), product_id) is not None


def test_c28_cascade_deletes_the_vendor_also_when_nothing_references_the_product(client: TestClient) -> None:
    """§Delete: "This holds also when nothing references the product"."""
    state = open_session(client, DEFAULT)
    session_id = state["session_id"]
    confirm(client, session_id, preview(client, session_id, op(
        "create_vendor", vendor_id="rv_lonely_vendor", vendor_label="Lonely",
        product={"product_id": "rv_lonely_product", "product_label": "Lonely", "product_class": PREPAID}))["preview_id"])

    refused = refusal(client, session_id, op("delete_product", vendor_id="rv_lonely_vendor", product_id="rv_lonely_product"))
    assert "cascade" in refused["details"]["choices"]
    assert {"rebind", "remove_dependents"} <= set(refused["details"]["unavailable"])
    body = preview(client, session_id, op("delete_product", vendor_id="rv_lonely_vendor",
                                          product_id="rv_lonely_product", on_reference="cascade"))
    assert ("vendor", "rv_lonely_vendor") in {(i["kind"], i["id"]) for i in body["removed"]}
    after = doc_of(confirm(client, session_id, body["preview_id"]))
    assert "rv_lonely_vendor" not in {v["vendor_id"] for v in vendors(after)}
    assert after == doc_of(state)


def test_c28_the_other_paths_are_usable_when_the_same_batch_adds_another_product(client: TestClient) -> None:
    """§Delete: refuse, rebind and remove_dependents are refused "unless the
    same batch adds another product to the vendor or deletes the vendor"."""
    state = open_session(client, DEFAULT)
    session_id, doc = state["session_id"], doc_of(state)
    vendor_id, product_id = linked_last_products(doc, ("product_links",))[0]
    body = preview(
        client, session_id,
        op("create_product", vendor_id=vendor_id, product_id="rv_replacement", product_label="Replacement",
           product_class=PREPAID),
        op("delete_product", vendor_id=vendor_id, product_id=product_id, on_reference="remove_dependents"))
    after = body["document"]["parsed"]
    assert find_product(after, product_id) is None
    assert find_product(after, "rv_replacement")[0]["vendor_id"] == vendor_id
    assert ("vendor", vendor_id) not in {(i["kind"], i["id"]) for i in body["removed"]}


# ===================================================================== C29


def issuers(doc: dict[str, Any]) -> list[tuple[str, str]]:
    """Shipped issuers: a vendor whose one product holds balances."""
    return [(v["vendor_id"], p["product_id"]) for v, p in products(doc)
            if p.get("balance_container_ref") and len(v["products"]) == 1]


PARTY_FIX_OPS = {"set_fee_parties", "set_demand_parties", "set_role_binding"}
INVOICE_EVENTS = ("invoice_transaction_event", "settlement_resolution_event")
PRODUCT_FIELDS = ("product_id", "creditor_product_id", "debtor_product_id",
                  "beneficiary_product_id", "payer_product_id")


def assert_fix_shape(fix: dict[str, Any], cat: dict[str, Any]) -> None:
    """Each entry has the loader code it repairs, a sentence that says what
    changes, and the list of catalog operations that repair it."""
    names = {e["name"] for e in cat["operations"] + cat["kits"]}
    assert isinstance(fix["code"], str) and fix["code"].startswith("E_")
    assert isinstance(fix["text"], str) and len(fix["text"].split()) > 3
    assert fix["operations"], "a fix names the operations that repair it"
    for call in fix["operations"]:
        assert call["op"] in names, f"{call['op']} is not a catalog operation"
        assert isinstance(call["args"], dict)


def second_product(vendor_id: str) -> dict[str, Any]:
    return op("create_product", vendor_id=vendor_id, product_id="rv_second_card",
              product_label="Second card", product_class=PREPAID)


def party_sides(doc: dict[str, Any], profile_id: str) -> dict[tuple[str, str, str], str]:
    """Every fee and settlement-demand side of a profile: (kind, id, side) -> role."""
    prof = profile(doc, profile_id)
    out: dict[tuple[str, str, str], str] = {}
    for seq in prof.get("fee_sequences") or []:
        for fee in seq.get("fees") or []:
            for side in ("beneficiary_role", "payer_role"):
                if side in fee:
                    out[("fee", fee["fee_id"], side)] = fee[side]
    for seq in prof.get("settlement_demand_sequences") or []:
        for sd in seq.get("settlement_demands") or []:
            for side in ("creditor_role", "debtor_role"):
                out[("demand", sd["settlement_demand_id"], side)] = sd[side]
    return out


def test_c29_a_second_product_on_a_shipped_issuer_offers_the_party_fix_and_it_makes_the_document_valid(
        client: TestClient) -> None:
    state = open_session(client, DEFAULT)
    session_id, doc = state["session_id"], doc_of(state)
    cat = catalog(client, session_id)
    shipped = issuers(doc)
    assert len(shipped) >= 2, "the default world ships two issuers"

    for vendor_id, product_id in shipped:
        batch = [second_product(vendor_id)]
        body = preview(client, session_id, *batch)
        # The preview succeeds and says what the batch leaves open.
        assert "E_INVOICE_PARTY_PRODUCT_MISSING" in error_codes(body["validation"])
        assert body["valid"] is False
        fixes = [f for f in body["companion_fixes"] if f["code"] == "E_INVOICE_PARTY_PRODUCT_MISSING"]
        assert len(fixes) == 1, body["companion_fixes"]
        (fix,) = fixes
        assert_fix_shape(fix, cat)
        assert {call["op"] for call in fix["operations"]} <= PARTY_FIX_OPS
        assert vendor_id in fix["text"] or product_id in fix["text"]
        # The editor never applies a fix unasked.
        assert text_of(get_state(client, session_id)) == text_of(state)

        # The author accepts the fix: its operations join the same batch, previewed again.
        fixed = preview(client, session_id, *batch, *fix["operations"])
        assert fixed["valid"] is True, error_codes(fixed["validation"])
        assert fixed["companion_fixes"] == []
        after = fixed["document"]["parsed"]
        vendor, original = find_product(after, product_id)
        assert {p["product_id"] for p in vendor["products"]} == {product_id, "rv_second_card"}

        # Every side that named the vendor alone now names the product the vendor owned before.
        profile_id = original["pipeline_profile_id"]
        before_roles, after_roles = roles_of(find_product(doc, product_id)[1]), roles_of(original)
        changed = {key: (role, party_sides(after, profile_id)[key])
                   for key, role in party_sides(doc, profile_id).items()
                   if party_sides(after, profile_id)[key] != role}
        assert changed, "the fix points at least one side at a role that names the product"
        for (kind, ident, side), (old, new) in changed.items():
            assert before_roles[old] == {"agent_id": vendor_id}, f"{kind} {ident} {side}: {old} named the vendor alone"
            assert after_roles[new].get("product_id") == product_id, f"{kind} {ident} {side}: {new} names the product"
        # The original role stays as it was, because a path_pattern may use it.
        for role, selector in before_roles.items():
            assert after_roles[role] == selector
        # The chosen role names the right product on every product that binds the profile.
        for v, p in products(after):
            if p.get("pipeline_profile_id") == profile_id and p["product_id"] != "rv_second_card":
                for _, new in changed.values():
                    assert roles_of(p)[new].get("product_id") == p["product_id"], (v["vendor_id"], new)

    # The list is computed on the document the whole batch leaves.
    vendor_id, _ = shipped[0]
    undone_in_batch = preview(client, session_id, second_product(vendor_id),
                              op("delete_product", vendor_id=vendor_id, product_id="rv_second_card"))
    assert undone_in_batch["valid"] is True and undone_in_batch["companion_fixes"] == []

    # No fix is offered when the vendor already owned several products.
    draft = open_session(client, DEFAULT)
    confirm(client, draft["session_id"], preview(client, draft["session_id"], second_product(vendor_id))["preview_id"])
    still_open = preview(client, draft["session_id"], op(
        "create_product", vendor_id=vendor_id, product_id="rv_third_card", product_label="Third card",
        product_class=PREPAID))
    assert "E_INVOICE_PARTY_PRODUCT_MISSING" in error_codes(still_open["validation"])
    assert [f for f in still_open["companion_fixes"] if f["code"] == "E_INVOICE_PARTY_PRODUCT_MISSING"] == []
    first = preview(client, session_id, second_product(vendor_id))
    confirm(client, session_id, preview(client, session_id, second_product(vendor_id),
                                        *first["companion_fixes"][0]["operations"])["preview_id"])
    third = preview(client, session_id, op("create_product", vendor_id=vendor_id, product_id="rv_third_card",
                                           product_label="Third card", product_class=PREPAID))
    assert [f for f in third["companion_fixes"] if f["code"] == "E_INVOICE_PARTY_PRODUCT_MISSING"] == []


def test_c29_the_party_fix_adds_a_role_when_none_names_the_product(client: TestClient) -> None:
    """§Companion fixes: "The fix reuses a role already bound to that product,
    or adds one with `set_role_binding`. The original role stays as it was"."""
    state = open_session(client, DEFAULT)
    session_id = state["session_id"]
    cat = catalog(client, session_id)
    trigger = next(e["id"] for e in cat["helpers"]["references"]["trigger"])
    # A vendor whose one product binds a single role, naming the vendor alone, and charges a fee under it.
    built = confirm(client, session_id, preview(
        client, session_id,
        op("create_profile", pipeline_profile_id="rv_profile"),
        op("add_container", pipeline_profile_id="rv_profile", container_ref="rv_vault",
           path_pattern="[Container][{self_agent}][Vault]"),
        op("add_fee_sequence", pipeline_profile_id="rv_profile", sequence_id="rv_fees"),
        op("add_fee", pipeline_profile_id="rv_profile", sequence_id="rv_fees", fee_id="rv_fee",
           trigger_ids=[trigger], beneficiary_role="self_agent", payer_role="ctx.instrument", amount_percentage=0.001,
           invoice_issue_date_policy="same_day", payment_due_date_policy="same_day",
           settlement_value_date_policy="same_day"),
        op("add_payment_policy", pipeline_profile_id="rv_profile", applies_to_category="fee",
           source_container_ref="rv_vault"),
        op("create_vendor", vendor_id="rv_vendor", vendor_label="Review vendor", product={
            "product_id": "rv_product", "product_label": "Review product", "product_class": "SinkProduct",
            "pipeline_profile_id": "rv_profile", "entity_roles": {"self_agent": {"agent_id": "rv_vendor"}}}),
    )["preview_id"])
    assert built["valid"] is True, error_codes(built["validation"])

    batch = [second_product("rv_vendor")]
    body = preview(client, session_id, *batch)
    assert "E_INVOICE_PARTY_PRODUCT_MISSING" in error_codes(body["validation"])
    (fix,) = body["companion_fixes"]
    assert_fix_shape(fix, catalog(client, session_id))
    bindings = [c for c in fix["operations"] if c["op"] == "set_role_binding"]
    assert len(bindings) == 1, fix["operations"]
    assert bindings[0]["args"]["product_id"] == "rv_product"
    assert bindings[0]["args"]["selector"] == {"product_id": "rv_product"}
    new_role = bindings[0]["args"]["role"]
    assert new_role != "self_agent" and new_role in fix["text"]
    assert [c["op"] for c in fix["operations"] if c["op"] != "set_role_binding"] == ["set_fee_parties"]

    fixed = preview(client, session_id, *batch, *fix["operations"])
    assert fixed["valid"] is True, error_codes(fixed["validation"])
    assert fixed["companion_fixes"] == []
    _, product = find_product(fixed["document"]["parsed"], "rv_product")
    assert roles_of(product) == {"self_agent": {"agent_id": "rv_vendor"}, new_role: {"product_id": "rv_product"}}
    fee = profile(fixed["document"]["parsed"], "rv_profile")["fee_sequences"][0]["fees"][0]
    assert new_role in (fee["beneficiary_role"], fee.get("beneficiary_product_role"))
    # The container path that uses the original role still resolves.
    assert profile(fixed["document"]["parsed"], "rv_profile")["value_container_construction"][0]["path_pattern"] == (
        "[Container][{self_agent}][Vault]")


def names_product(data: dict[str, Any], product_id: str) -> bool:
    return product_id in [data.get(field) for field in PRODUCT_FIELDS]


def invoice_trail(events: list[dict[str, Any]], product_id: Optional[str] = None) -> list[tuple[str, dict[str, Any]]]:
    """Invoices and settlement resolutions, in order, with the transfers that
    paid them; all of them, or those that name the product."""
    transfers = {e["data"]["transfer_id"]: e["data"] for e in events if e["event"] == "value_transfer_event"}
    trail: list[tuple[str, dict[str, Any]]] = []
    for event in events:
        if event["event"] not in INVOICE_EVENTS:
            continue
        data = event["data"]
        if product_id is not None and not names_product(data, product_id):
            continue
        trail.append((event["event"], data))
        for transfer_id in data.get("transfer_ids") or []:
            trail.append(("value_transfer_event", transfers[transfer_id]))
    return trail


#: The default world invoices its monthly fees on the first day of the next
#: month and they fall due five days later: 40 ticks from 2026-01-01 pass both.
C29_TICKS = 40


def single_product_vendors(doc: dict[str, Any]) -> list[tuple[str, str]]:
    return [(v["vendor_id"], v["products"][0]["product_id"]) for v in vendors(doc) if len(v["products"]) == 1]


@pytest.mark.parametrize("case", ["unchanged_world", "with_withdrawals", "second_product_cloned"])
async def test_c29_after_the_party_fix_the_original_product_pays_and_receives_as_before(
        client: TestClient, case: str) -> None:
    """Export the fixed world, load it with the real loader, run it in the
    real engine, and compare every invoice and settlement event that names the
    original product with a run of the world before the batch (same seed)."""
    state = open_session(client, DEFAULT)
    session_id, doc = state["session_id"], doc_of(state)
    if case == "with_withdrawals":
        # The shipped Pop never withdraws. With a withdraw cadence the issuer is also
        # the debtor of sd_withdraw_issuer_to_rail, a side the fix rewrites.
        prepare = [op("update_product_link", pop_id=p["pop_id"], product_id=link["product_id"], withdraws_per_month=6)
                   for p in pops(doc) for link in p["product_links"]]
        confirm(client, session_id, preview(client, session_id, *prepare)["preview_id"])
        before_text = export(client, session_id)
    else:
        before_text = DEFAULT_WORLD.read_text(encoding="utf-8")
    seed = yaml.safe_load(before_text)["scenario"]["seed"]
    baseline = await run_ticks(before_text, C29_TICKS)
    shipped_issuers = issuers(doc)

    def batch_for(vendor_id: str, product_id: str) -> list[dict[str, Any]]:
        if case == "second_product_cloned":
            return [op("clone_product", vendor_id=vendor_id, product_id=product_id, new_product_id="rv_second_card")]
        return [second_product(vendor_id)]

    # Every vendor of the world that owns one product and is named alone on a contract;
    # the shipped issuers are among them.
    reached = []
    for vendor_id, product_id in single_product_vendors(doc):
        body = preview(client, session_id, *batch_for(vendor_id, product_id))
        if "E_INVOICE_PARTY_PRODUCT_MISSING" in error_codes(body["validation"]):
            reached.append((vendor_id, product_id))
    assert set(shipped_issuers) <= set(reached)
    if case != "unchanged_world":
        reached = shipped_issuers

    observed: dict[str, Any] = {}
    for vendor_id, product_id in reached:
        batch = batch_for(vendor_id, product_id)
        (fix,) = [f for f in preview(client, session_id, *batch)["companion_fixes"]
                  if f["code"] == "E_INVOICE_PARTY_PRODUCT_MISSING"]
        applied = confirm(client, session_id, preview(client, session_id, *batch, *fix["operations"])["preview_id"])
        assert applied["valid"] is True, error_codes(applied["validation"])
        fixed_text = export(client, session_id)
        assert yaml.safe_load(fixed_text)["scenario"]["seed"] == seed
        events = await run_ticks(fixed_text, C29_TICKS)

        expected = invoice_trail(baseline, product_id)
        actual = invoice_trail(events, product_id)

        invoices = [d for name, d in expected if name == "invoice_transaction_event"]
        paid = [d for name, d in expected if name == "settlement_resolution_event" and d["final_status"] == "paid"]
        pays_fee = [d for d in paid if d["invoice_category"] == "fee" and d["payer_product_id"] == product_id]
        pays_demand = [d for d in paid if d["invoice_category"] == "settlement_demand"
                       and d["payer_product_id"] == product_id]
        receives = [d for d in paid if d["beneficiary_product_id"] == product_id
                    and d["payer_product_id"] != product_id]
        assert invoices and paid, f"{product_id} was invoiced and paid in {C29_TICKS} ticks"
        if (vendor_id, product_id) in shipped_issuers:
            # The run is long enough: the issuer paid fees, paid settlement, and was paid.
            assert pays_fee and pays_demand and receives, (len(pays_fee), len(pays_demand), len(receives))
        if case == "with_withdrawals":
            assert [d for d in pays_demand if d["settlement_demand_id"] == "sd_withdraw_issuer_to_rail"], (
                "the issuer paid a withdrawal to the rail")

        assert len(actual) == len(expected)
        for got, want in zip(actual, expected):
            assert got == want
        # The second product took no part: nothing was invoiced to it or by it.
        assert invoice_trail(events, "rv_second_card") == []
        # A profile the fix changed may be shared: every other party's trail is unchanged too.
        assert invoice_trail(events) == invoice_trail(baseline)

        observed[product_id] = {
            "invoices": len(invoices), "paid": len(paid), "fee_invoices_paid_by_it": len(pays_fee),
            "demand_invoices_paid_by_it": len(pays_demand), "paid_to_it": len(receives),
            "amount_paid_by_it": round(sum(money(d["settled_amount"]) for d in pays_fee + pays_demand), 2),
            "amount_paid_to_it": round(sum(money(d["settled_amount"]) for d in receives), 2),
            "trail_events": len(expected),
        }
        undo(client, session_id)
    print(f"\nC29 party fix, case={case}, seed={seed}, ticks={C29_TICKS}: {observed}")


def load_payments(events: list[dict[str, Any]], pop_id: str) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
    """Each paid `sd_load_pop_to_rail` invoice of the Pop with the transfers that paid it."""
    transfers = {e["data"]["transfer_id"]: e["data"] for e in events if e["event"] == "value_transfer_event"}
    accrued_ticks = {d["tick_id"] for d in events_named(events, "settlement_demand_event")
                     if d["settlement_demand_id"] == "sd_load_pop_to_rail" and d.get("pop_id") == pop_id}
    out = []
    for resolution in events_named(events, "settlement_resolution_event"):
        if resolution["settlement_demand_id"] != "sd_load_pop_to_rail" or resolution["final_status"] != "paid":
            continue
        legs = [transfers[t] for t in resolution["transfer_ids"]]
        assert legs, f"a paid invoice names the transfers that paid it: {resolution}"
        if all(leg.get("pop_id") == pop_id for leg in legs):
            out.append((resolution, legs))
    # Every tick in which the Pop's Load accrued a demand, it was paid (same_day rail).
    assert accrued_ticks <= {resolution["tick_id"] for resolution, _ in out}
    return out


FIRST_POP_CASH_SHARE = 0.9


def bank_first_pop_batch(doc: dict[str, Any], cat: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Bank the first Pop of a world in which no Pop is banked, at a custodian
    the catalog offers, and give both Pops funds to load with. The claim opens
    small so a Load draws the claim and then cash."""
    assert all("custodian_product" not in p["own_funds"] for p in pops(doc)), "no Pop is banked yet"
    first, others = pops(doc)[0], pops(doc)[1:]
    offered = [e for e in cat["helpers"]["references"]["product"] if e["product_class"] == CUSTODIAN]
    assert offered, "the world has a custodian the Pop can bind"
    custodian = offered[0]
    _, custodian_product = find_product(doc, custodian["id"])
    cash_container = next(row for row in custodian_product["pipeline_role_bindings"]["value_container_balances"])
    opening, income = 100.0, 10.0
    claim = round((1 - FIRST_POP_CASH_SHARE) * opening * first["pop_count"], 2)
    batch = [
        op("set_own_funds", pop_id=first["pop_id"], opening_amount=opening, daily_income=income),
        op("bind_pop_custodian", pop_id=first["pop_id"], custodian_product={"product_id": custodian["id"]},
           cash_share=FIRST_POP_CASH_SHARE),
        op("set_deposit_opening", product_id=custodian["id"], holder_id=first["pop_id"], claim_ref="own_funds",
           opening_amount=claim, currency=doc["money"]["default_currency"]),
        op("set_container_opening", product_id=custodian["id"], container_ref=cash_container["container_ref"],
           opening_amount=cash_container["opening_amount"] + claim, currency=cash_container["currency"]),
    ]
    for pop in [first, *others]:
        if pop is not first:
            batch.append(op("set_own_funds", pop_id=pop["pop_id"], opening_amount=opening, daily_income=income))
        for link in pop["product_links"]:
            # An instrument that opens full never loads: start empty, with cardholders.
            batch.append(op("update_product_link", pop_id=pop["pop_id"], product_id=link["product_id"],
                            opening_balance=0.0, onboarded_count=pop["pop_count"] // 10))
    return batch, {"pop_id": first["pop_id"], "custodian": custodian["id"], "claim": claim,
                   "others": [p["pop_id"] for p in others]}


async def test_c29_banking_the_first_pop_offers_the_debtor_fix_and_the_load_is_paid_from_claim_then_cash(
        client: TestClient) -> None:
    state = open_session(client, FIXTURE)
    session_id, doc = state["session_id"], doc_of(state)
    cat = catalog(client, session_id)
    assert [sd["debtor_role"] for _, sd in demand(doc, "sd_load_pop_to_rail")] == ["ctx.pop"]
    batch, facts = bank_first_pop_batch(doc, cat)

    body = preview(client, session_id, *batch)
    assert error_codes(body["validation"]) == ["E_POP_SETTLEMENT_INVALID"]
    fixes = [f for f in body["companion_fixes"] if f["code"] == "E_POP_SETTLEMENT_INVALID"]
    assert len(fixes) == 1 and len(body["companion_fixes"]) == 1, body["companion_fixes"]
    (fix,) = fixes
    assert_fix_shape(fix, cat)
    assert "load_payer" in fix["text"]
    parties = [c for c in fix["operations"] if c["op"] == "set_demand_parties"]
    assert len(parties) == 1 and parties[0]["args"]["debtor_role"] == "load_payer"
    assert parties[0]["args"]["settlement_demand_id"] == "sd_load_pop_to_rail"
    assert text_of(get_state(client, session_id)) == text_of(state), "a fix is never applied unasked"

    fixed = preview(client, session_id, *batch, *fix["operations"])
    assert fixed["valid"] is True, error_codes(fixed["validation"])
    assert fixed["companion_fixes"] == []
    after = fixed["document"]["parsed"]
    for _, sd in demand(after, "sd_load_pop_to_rail"):
        assert sd["debtor_role"] == "load_payer"
        assert "Load-Funding" in sd["trigger_ids"]
    confirm(client, session_id, fixed["preview_id"])

    # Money facts, Load row: debtor load_payer, payment source "Pop claim and/or cash".
    events = await run_ticks(export(client, session_id), 4)
    banked = load_payments(events, facts["pop_id"])
    assert banked, "the banked Pop's Load was invoiced and paid"
    from_claim = from_cash = 0.0
    for resolution, legs in banked:
        assert round(sum(money(leg["amount"]) for leg in legs), 2) == money(resolution["settled_amount"])
        claim_seen_cash = False
        for leg in legs:
            assert leg["status"] == "executed"
            if leg["source_holder_id"] is not None:
                # The Pop's claim at its custodian, drawn before any cash.
                assert not claim_seen_cash, "claim first, then cash"
                assert leg["source_holder_id"] == facts["pop_id"] and leg["source_claim_ref"] == "own_funds"
                assert leg["source_product_id"] == facts["custodian"]
                from_claim += money(leg["amount"])
            else:
                assert leg["source_container_ref"] == "pop_cash" and leg["source_product_id"] == facts["pop_id"]
                claim_seen_cash = True
                from_cash += money(leg["amount"])
    assert from_claim > 0 and from_cash > 0, (from_claim, from_cash)
    # One Load drew both: what was left of the claim, then cash for the rest.
    split = [(r, legs) for r, legs in banked if len(legs) == 2]
    assert split, [len(legs) for _, legs in banked]
    split_resolution, split_legs = split[0]
    assert split_legs[0]["source_claim_ref"] == "own_funds" and split_legs[1]["source_container_ref"] == "pop_cash"

    # The Pops that stayed unbanked pay the same rail from their cash.
    unbanked_paid = {}
    for pop_id in facts["others"]:
        paid = load_payments(events, pop_id)
        assert paid, f"{pop_id} loaded"
        for _, legs in paid:
            for leg in legs:
                assert leg["source_container_ref"] == "pop_cash" and leg["source_product_id"] == pop_id
                assert leg["source_holder_id"] is None and leg["source_claim_ref"] is None
        unbanked_paid[pop_id] = round(sum(money(r["settled_amount"]) for r, _ in paid), 2)
    print(f"\nC29 bank first Pop: ticks=4, pop={facts['pop_id']}, opening claim={facts['claim']}, "
          f"load invoices paid={len(banked)}, from claim={round(from_claim, 2)}, from cash={round(from_cash, 2)}, "
          f"split load of tick {split_resolution['tick_id']}={money(split_resolution['settled_amount'])} "
          f"(claim leg {money(split_legs[0]['amount'])}, cash leg {money(split_legs[1]['amount'])}), "
          f"unbanked Pops paid from cash={unbanked_paid}")


async def test_c29_the_debtor_fix_adds_the_load_funding_triggers_a_rail_lacks(client: TestClient) -> None:
    """§Companion fixes, second row: `set_demand_parties` to `load_payer`, and
    the `Load-Funding` triggers on `sd_load_pop_to_rail` and
    `fee_funding_rail_load`. A world in which no Pop is banked loads without
    those triggers; banking the first Pop needs them."""
    state = open_session(client, FIXTURE)
    session_id, doc = state["session_id"], doc_of(state)
    (rail_profile, load_demand), = demand(doc, "sd_load_pop_to_rail")
    load_fee = next(fee for seq in profile(doc, rail_profile)["fee_sequences"] for fee in seq["fees"]
                    if fee["fee_id"] == "fee_funding_rail_load")
    without = lambda triggers: [t for t in triggers if t != "Load-Funding"]  # noqa: E731
    assert "Load-Funding" in load_demand["trigger_ids"] and "Load-Funding" in load_fee["trigger_ids"]
    stripped = confirm(client, session_id, preview(
        client, session_id,
        op("update_settlement_demand", pipeline_profile_id=rail_profile, settlement_demand_id="sd_load_pop_to_rail",
           trigger_ids=without(load_demand["trigger_ids"])),
        op("update_fee", pipeline_profile_id=rail_profile, fee_id="fee_funding_rail_load",
           trigger_ids=without(load_fee["trigger_ids"])))["preview_id"])
    assert stripped["valid"] is True, "an unbanked world needs no Load-Funding trigger"
    doc = doc_of(stripped)
    cat = catalog(client, session_id)

    batch, facts = bank_first_pop_batch(doc, cat)
    body = preview(client, session_id, *batch)
    assert body["valid"] is False
    (fix,) = body["companion_fixes"]
    assert fix["code"] == "E_POP_SETTLEMENT_INVALID"
    assert_fix_shape(fix, cat)
    assert "Load-Funding" in fix["text"]

    fixed = preview(client, session_id, *batch, *fix["operations"])
    assert fixed["valid"] is True, error_codes(fixed["validation"])
    assert "E_LOAD_FUNDING_UNTRIGGERED" not in error_codes(fixed["validation"])
    assert fixed["companion_fixes"] == []
    after = fixed["document"]["parsed"]
    (_, load_demand_after), = demand(after, "sd_load_pop_to_rail")
    assert load_demand_after["debtor_role"] == "load_payer"
    assert set(load_demand_after["trigger_ids"]) == set(load_demand["trigger_ids"])
    load_fee_after = next(fee for seq in profile(after, rail_profile)["fee_sequences"] for fee in seq["fees"]
                          if fee["fee_id"] == "fee_funding_rail_load")
    assert set(load_fee_after["trigger_ids"]) == set(load_fee["trigger_ids"])
    confirm(client, session_id, fixed["preview_id"])

    events = await run_ticks(export(client, session_id), 3)
    banked = load_payments(events, facts["pop_id"])
    assert banked, "the banked Pop's Load reached the rail as Load-Funding and was paid"
    assert any(leg["source_holder_id"] == facts["pop_id"] and leg["source_product_id"] == facts["custodian"]
               for _, legs in banked for leg in legs)
    accrued = [d for d in events_named(events, "settlement_demand_event")
               if d["settlement_demand_id"] == "sd_load_pop_to_rail" and d.get("pop_id") == facts["pop_id"]]
    assert accrued and {d["trigger_id"] for d in accrued} == {"Load-Funding"}
    fees = [d for d in events_named(events, "fee_accrual_event")
            if d["fee_id"] == "fee_funding_rail_load" and d["trigger_id"] == "Load-Funding"]
    assert fees, "the rail's load fee accrues on the forwarded Load"
    print(f"\nC29 debtor fix with Load-Funding triggers: ticks=3, pop={facts['pop_id']}, "
          f"load invoices paid={len(banked)}, "
          f"paid={round(sum(money(r['settled_amount']) for r, _ in banked), 2)}, "
          f"demands accrued on Load-Funding={len(accrued)}, load fees accrued on Load-Funding={len(fees)}")


async def test_c29_unbanking_the_last_pop_offers_the_debtor_fix_and_the_load_is_paid_from_cash(
        client: TestClient) -> None:
    state = open_session(client, DEFAULT)
    session_id, doc = state["session_id"], doc_of(state)
    cat = catalog(client, session_id)
    banked = [p for p in pops(doc) if "custodian_product" in p["own_funds"]]
    assert len(banked) == 1 and len(pops(doc)) == 1, "the default world's only Pop is banked"
    pop_id = banked[0]["pop_id"]
    assert opening_rows(doc, pop_id), "it opens with a claim row"
    triggers_before = {profile_id: list(sd["trigger_ids"]) for profile_id, sd in demand(doc, "sd_load_pop_to_rail")}
    assert all(sd["debtor_role"] == "load_payer" for _, sd in demand(doc, "sd_load_pop_to_rail"))

    batch = [op("unbind_pop_custodian", pop_id=pop_id)]
    body = preview(client, session_id, *batch)
    assert error_codes(body["validation"]) == ["E_POP_SETTLEMENT_INVALID"]
    assert len(body["companion_fixes"]) == 1, body["companion_fixes"]
    (fix,) = body["companion_fixes"]
    assert fix["code"] == "E_POP_SETTLEMENT_INVALID"
    assert_fix_shape(fix, cat)
    assert "ctx.pop" in fix["text"]
    assert [c["op"] for c in fix["operations"]] == ["set_demand_parties"]
    assert fix["operations"][0]["args"]["debtor_role"] == "ctx.pop"

    fixed = preview(client, session_id, *batch, *fix["operations"])
    assert fixed["valid"] is True, error_codes(fixed["validation"])
    assert fixed["companion_fixes"] == []
    after = fixed["document"]["parsed"]
    own_funds = find_pop(after, pop_id)["own_funds"]
    assert "custodian_product" not in own_funds and own_funds["cash_share"] == 1
    assert opening_rows(after, pop_id) == [], "unbinding clears the Pop's opening row"
    for profile_id, sd in demand(after, "sd_load_pop_to_rail"):
        assert sd["debtor_role"] == "ctx.pop"
        assert sd["trigger_ids"] == triggers_before[profile_id], "Load-Funding triggers stay"
    confirm(client, session_id, fixed["preview_id"])

    # Money facts, Load row: debtor ctx.pop, paid from the Pop's cash.
    events = await run_ticks(export(client, session_id), 4)
    paid = load_payments(events, pop_id)
    assert paid, "the Pop's Loads were invoiced and paid"
    for resolution, legs in paid:
        assert resolution["debtor_agent_id"] == pop_id
        assert len(legs) == 1
        (leg,) = legs
        assert leg["status"] == "executed"
        assert leg["source_container_ref"] == "pop_cash" and leg["source_product_id"] == pop_id
        assert leg["source_holder_id"] is None and leg["source_claim_ref"] is None
        assert money(leg["amount"]) == money(resolution["settled_amount"])
    banks = {p["product_id"] for _, p in custodians(after)}
    assert not [t for t in events_named(events, "value_transfer_event")
                if (t.get("source_holder_id") == pop_id and t.get("source_product_id") in banks)
                or (t.get("destination_holder_id") == pop_id and t.get("destination_product_id") in banks)], (
        "an unbanked Pop holds no claim at a custodian")
    print(f"\nC29 unbank last Pop: ticks=4, pop={pop_id}, load invoices paid={len(paid)}, "
          f"paid from pop_cash={round(sum(money(r['settled_amount']) for r, _ in paid), 2)}")


def test_c29_the_fix_list_is_empty_when_no_rule_applies(client: TestClient) -> None:
    for template in (DEFAULT, FIXTURE):
        state = open_session(client, template)
        vendor = vendors(doc_of(state))[0]
        body = preview(client, state["session_id"],
                       op("update_vendor", vendor_id=vendor["vendor_id"], vendor_label="Renamed for review"))
        assert body["valid"] is True
        assert body["companion_fixes"] == []
    # Banking a second Pop where one is banked already changes no debtor.
    state = open_session(client, DEFAULT)
    session_id, doc = state["session_id"], doc_of(state)
    _, custodian = custodians(doc)[0]
    body = preview(client, session_id, op(
        "create_pop", pop_id="rv_second_pop", pop_label="Second", pop_count=100, daily_onboard=0.1, daily_active=0.5,
        daily_transact_amount=10.0, refund_to_purchase_ratio=0.0,
        own_funds={"opening_amount": 10.0, "daily_income": 1.0,
                   "custodian_product": {"product_id": custodian["product_id"]}, "cash_share": 1.0},
        spending_needs=[{"geography": "domestic", "category": "groceries", "presence": "in_person",
                         "share": 1.0, "avg_ticket": 10.0}]))
    assert body["valid"] is True, error_codes(body["validation"])
    assert body["companion_fixes"] == []


# ===================================================================== C30


def test_c30_delete_pop_on_a_banked_pop_does_not_offer_rebind(client: TestClient) -> None:
    state = open_session(client, DEFAULT)
    session_id, doc = state["session_id"], doc_of(state)
    pop = next(p for p in pops(doc) if "custodian_product" in p["own_funds"])
    pop_id = pop["pop_id"]
    rows = opening_rows(doc, pop_id)
    assert rows, "a banked Pop with cash_share below 1 has a custodian opening row"

    # The catalog entry of delete_pop does not offer rebind, nor a map for it.
    arguments = entry_of(catalog(client, session_id), "delete_pop")["arguments"]["properties"]
    assert "rebind" not in arguments["on_reference"]["enum"]
    assert "rebind_map" not in arguments
    assert {"refuse", "remove_dependents"} <= set(arguments["on_reference"]["enum"])

    # Default on_reference: refused, the row is listed, and rebind is not among the paths.
    refused = refusal(client, session_id, op("delete_pop", pop_id=pop_id))
    details = refused["details"]
    assert len(details["references"]) == len(rows)
    assert all(pop_id in ref["path"] and "deposit_opening" in ref["kind"] for ref in details["references"])
    assert "remove_dependents" in details["choices"]
    assert "rebind" not in details["choices"]
    # The dialog hides rebind for delete_pop: it is not a disabled path either.
    assert "rebind" not in (details.get("unavailable") or {})
    assert "rebind" not in refused["message"].split("Choose on_reference:")[-1]

    # A call that asks for it is refused with a named reason, whatever the map.
    other_holder = next(row["holder_id"] for _, c in custodians(doc)
                        for row in c["deposit_opening_balances"] if row["holder_id"] != pop_id)
    reasons = set()
    for extra in ({}, {"rebind_map": {"*": {"pop_id": other_holder}}}):
        asked = refusal(client, session_id, op("delete_pop", pop_id=pop_id, on_reference="rebind", **extra))
        reasons.add(asked["reason"])
        assert "rebind" in asked["reason"], asked["reason"]
        assert asked["reason"] not in ("references_remain", "invalid_arguments", "missing_argument")
        assert "rebind" in asked["message"]
    assert len(reasons) == 1, f"one stable reason: {reasons}"
    assert text_of(get_state(client, session_id)) == text_of(state)


def test_c30_remove_dependents_removes_the_custodian_row_and_undo_restores_it(client: TestClient) -> None:
    state = open_session(client, DEFAULT)
    session_id, doc = state["session_id"], doc_of(state)
    # A second, unbanked Pop keeps the world standing once the banked one is gone.
    banked = next(p for p in pops(doc) if "custodian_product" in p["own_funds"])
    pop_id = banked["pop_id"]
    rows = opening_rows(doc, pop_id)
    other_rows = [row for _, c in custodians(doc) for row in c["deposit_opening_balances"] if row["holder_id"] != pop_id]

    body = preview(client, session_id, op("delete_pop", pop_id=pop_id, on_reference="remove_dependents"))
    removed = {(item["kind"], item["id"]) for item in body["removed"]}
    assert ("pop", pop_id) in removed
    assert len([1 for kind, ident in removed if kind == "deposit_opening" and pop_id in ident]) == len(rows)
    after = body["document"]["parsed"]
    assert find_pop(after, pop_id) is None
    assert opening_rows(after, pop_id) == []
    assert [row for _, c in custodians(after) for row in c["deposit_opening_balances"]] == other_rows
    # No opening row is left naming a holder nobody declares.
    assert "E_CLAIM_REF_INVALID" not in error_codes(body["validation"])
    assert "E_POP_CLAIM_OPENING_INVALID" not in error_codes(body["validation"])

    applied = confirm(client, session_id, body["preview_id"])
    assert opening_rows(doc_of(applied), pop_id) == []
    restored = undo(client, session_id)
    assert text_of(restored) == text_of(state)
    assert opening_rows(doc_of(restored), pop_id) == rows


def test_c30_an_unbanked_pop_is_deleted_without_a_question(client: TestClient) -> None:
    """The guided delete applies while a custodian opening row names the Pop."""
    state = open_session(client, FIXTURE)
    session_id, doc = state["session_id"], doc_of(state)
    pop = pops(doc)[-1]
    assert "custodian_product" not in pop["own_funds"] and opening_rows(doc, pop["pop_id"]) == []
    body = preview(client, session_id, op("delete_pop", pop_id=pop["pop_id"]))
    assert find_pop(body["document"]["parsed"], pop["pop_id"]) is None
    asked = refusal(client, session_id, op("delete_pop", pop_id=pop["pop_id"], on_reference="rebind"))
    assert "rebind" in asked["reason"]
