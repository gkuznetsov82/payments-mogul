"""Neighborhood flows, handoff 95 (ADR-0011 decision 6; spec 52 §Neighborhood
flows; spec 70 §Web client): the product snapshot field `bound_products`.
Handoff criteria 13 (second sentence) and 14 (the pytest).

Spec 52: every product entry of a snapshot carries `bound_products`, one
`{role, product_id}` element for each `pipeline_role_bindings` entry that
names a product, ordered by role, empty when the product binds no product. A
role that names only an agent is omitted, and so is a context reference. The
field is observability: no simulation outcome depends on it, and the TUI
ignores it.

Every expectation about a shipped world is computed from that world's config,
never from a literal vendor or product id. The ids written in this file are
invented ones, given to products the tests build themselves.
"""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import engine.api.server as server
from engine import yamlio
from engine.agents import product as product_module
from engine.agents.product import GenericProduct, build_product
from engine.config.loader import load_config
from engine.config.models import CONTEXT_REF_PREFIX, ProductConfig
from engine.simulation.engine import SimulationEngine


ROOT = Path(__file__).parent.parent
DEFAULT_CONFIG = ROOT / "configs" / "prototype_v3_runtime_example.yaml"
V0_CONFIG = ROOT / "configs" / "prototype_v0.yaml"
FIXTURE = Path(__file__).parent / "fixtures" / "v3_pipeline_full.yaml"

FIELD = "bound_products"

# Wall-clock fields of `tick_committed` (spec 40 §Tick cycle timing): the only
# payload values that differ between two runs of the same world.
WALL_CLOCK_KEYS = ("committed_at", "inter_tick_wait_ms")


# ---------------------------------------------------------------- helpers

def _engine_for(path: Path) -> SimulationEngine:
    cfg, _ = load_config(path)
    eng = SimulationEngine(cfg, config_path=path)
    eng.state_from_idle()
    return eng


def _write(tmp_path: Path, data: dict, name: str = "cfg.yaml") -> Path:
    p = tmp_path / name
    p.write_text(yamlio.dump(data), encoding="utf-8")
    return p


def _product_cfgs(cfg) -> list[tuple[str, ProductConfig]]:
    return [(v.vendor_id, p) for v in cfg.world.vendor_agents for p in v.products]


def _entries(snap: dict) -> dict[tuple[str, str], dict]:
    """Every product entry of a snapshot, keyed `(vendor_id, product_id)`."""
    return {(vid, pid): entry
            for vid, vendor in snap["vendors"].items()
            for pid, entry in vendor["products"].items()}


def _authored(cfg) -> dict[tuple[str, str], list[dict]]:
    """What spec 52 says each product carries, read from the loaded config:
    every role whose selector names a product id, ordered by role."""
    out: dict[tuple[str, str], list[dict]] = {}
    for vendor_id, p in _product_cfgs(cfg):
        roles = p.pipeline_role_bindings.entity_roles if p.pipeline_role_bindings else {}
        out[(vendor_id, p.product_id)] = [
            {"role": role, "product_id": roles[role].product_id}
            for role in sorted(roles) if roles[role].product_id]
    return out


def _authored_in_yaml(path: Path) -> dict[tuple[str, str], list[dict]]:
    """The same expectation read from the YAML text, so that it does not pass
    through the config models the engine reads."""
    data = yamlio.load(path.read_text(encoding="utf-8"))
    out: dict[tuple[str, str], list[dict]] = {}
    for vendor in data["world"]["vendor_agents"]:
        for p in vendor["products"]:
            roles = (p.get("pipeline_role_bindings") or {}).get("entity_roles") or {}
            out[(vendor["vendor_id"], p["product_id"])] = [
                {"role": role, "product_id": roles[role]["product_id"]}
                for role in sorted(roles) if roles[role].get("product_id")]
    return out


def _bound(snap: dict) -> dict[tuple[str, str], list[dict]]:
    return {key: entry[FIELD] for key, entry in _entries(snap).items()}


async def _run_ticks(eng: SimulationEngine, n: int = 1) -> list[dict]:
    q = eng.subscribe()
    for _ in range(n):
        await eng._run_one_tick(next_day_mode=True)
    out: list[dict] = []
    while True:
        try:
            out.append(q.get_nowait())
        except asyncio.QueueEmpty:
            eng.unsubscribe(q)
            return out


def _with_bindings(cfg: ProductConfig, entity_roles: dict) -> ProductConfig:
    """The product config with other role bindings, validated like an
    authored one."""
    data = cfg.model_dump()
    bindings = dict(data.get("pipeline_role_bindings") or {})
    bindings["entity_roles"] = entity_roles
    data["pipeline_role_bindings"] = bindings
    return ProductConfig.model_validate(data)


def _built(cfg: ProductConfig) -> GenericProduct:
    return build_product(cfg, "vendor_of_the_test", True, True)


@pytest.fixture(scope="module")
def default_world():
    """The loaded default config and a paused engine of it."""
    cfg, _ = load_config(DEFAULT_CONFIG)
    eng = SimulationEngine(cfg, config_path=DEFAULT_CONFIG)
    eng.state_from_idle()
    return cfg, eng


# ---------------------------------------------------------------- default world

def test_default_world_every_product_entry_carries_bound_products(default_world):
    """Criterion 13: present on every product snapshot entry; each element is
    `{role, product_id}` and nothing else."""
    cfg, eng = default_world
    entries = _entries(eng.build_snapshot())
    assert set(entries) == {(vid, p.product_id) for vid, p in _product_cfgs(cfg)}
    assert entries, "the default world has products"
    for key, entry in entries.items():
        assert FIELD in entry, key
        assert isinstance(entry[FIELD], list), key
        for element in entry[FIELD]:
            assert isinstance(element, dict), key
            assert set(element) == {"role", "product_id"}, key
            assert isinstance(element["role"], str) and element["role"], key
            assert isinstance(element["product_id"], str) and element["product_id"], key


def test_default_world_bound_products_are_the_authored_product_bindings(default_world):
    """Spec 52: one element per `pipeline_role_bindings` entry that names a
    product, with that role and that product id."""
    cfg, eng = default_world
    expected = _authored(cfg)
    assert _bound(eng.build_snapshot()) == expected
    # The same from the YAML text: the config models drop no binding.
    assert _authored_in_yaml(DEFAULT_CONFIG) == expected
    # The default world exercises the rule: a product binds a product other
    # than itself, and every product id it binds exists in the world.
    product_ids = {pid for _, pid in expected}
    others = {(key, e["product_id"]) for key, rows in expected.items() for e in rows
              if e["product_id"] != key[1]}
    assert others, "no product of the default world binds another product"
    assert {e["product_id"] for rows in expected.values() for e in rows} <= product_ids


def test_default_world_roles_naming_only_an_agent_are_absent(default_world):
    """Spec 52: "A role that names only an agent is omitted." A selector with
    an agent and a product names a product and stays."""
    cfg, eng = default_world
    bound = _bound(eng.build_snapshot())
    agent_only = 0
    for vendor_id, p in _product_cfgs(cfg):
        if p.pipeline_role_bindings is None:
            continue
        carried = {e["role"] for e in bound[(vendor_id, p.product_id)]}
        for role, selector in p.pipeline_role_bindings.entity_roles.items():
            if selector.product_id:
                assert role in carried, (p.product_id, role)
            else:
                assert role not in carried, (p.product_id, role)
                agent_only += 1 if selector.agent_id else 0
    assert agent_only, "the default world authors no role that names only an agent"


def test_default_world_bound_products_are_ordered_by_role(default_world):
    """Spec 52: "The array is ordered by `role` ascending.\""""
    cfg, eng = default_world
    bound = _bound(eng.build_snapshot())
    for key, rows in bound.items():
        roles = [e["role"] for e in rows]
        assert roles == sorted(roles), key
        assert len(roles) == len(set(roles)), key
    # Not the authoring order by accident: some product authors its
    # product-naming roles in another order than the one it carries.
    reordered = [
        p.product_id for vendor_id, p in _product_cfgs(cfg)
        if p.pipeline_role_bindings is not None
        and [r for r, s in p.pipeline_role_bindings.entity_roles.items() if s.product_id]
        != [e["role"] for e in bound[(vendor_id, p.product_id)]]]
    assert reordered, "every product of the default world authors its roles in role order"


# ---------------------------------------------------------------- no product binding

def test_product_without_role_bindings_carries_an_empty_array():
    """Criterion 13 / 14: a product that binds no product carries `[]`, not a
    missing key. `prototype_v0.yaml` authors no `pipeline_role_bindings`."""
    cfg, _ = load_config(V0_CONFIG)
    assert _product_cfgs(cfg)
    assert all(p.pipeline_role_bindings is None for _, p in _product_cfgs(cfg))
    eng = _engine_for(V0_CONFIG)
    entries = _entries(eng.build_snapshot())
    assert set(entries) == {(vid, p.product_id) for vid, p in _product_cfgs(cfg)}
    for key, entry in entries.items():
        assert FIELD in entry, key
        assert entry[FIELD] == [], key
        assert isinstance(entry[FIELD], list), key


async def test_product_whose_bindings_name_only_agents_carries_an_empty_array(tmp_path):
    """A product with role bindings that name an agent or a local sink, and no
    product, binds no product: the array is empty, before and after a tick."""
    data = yamlio.load(V0_CONFIG.read_text(encoding="utf-8"))
    for vendor in data["world"]["vendor_agents"]:
        for p in vendor["products"]:
            p["pipeline_role_bindings"] = {"entity_roles": {
                "owner_of_the_product": {"agent_id": vendor["vendor_id"]},
                "local_end": {"local": True}}}
    path = _write(tmp_path, data)
    cfg, _ = load_config(path)
    assert all(len(p.pipeline_role_bindings.entity_roles) == 2 for _, p in _product_cfgs(cfg))
    eng = _engine_for(path)
    assert all(rows == [] for rows in _bound(eng.build_snapshot()).values())
    await _run_ticks(eng, 1)
    assert all(rows == [] for rows in _bound(eng.build_snapshot()).values())


# ---------------------------------------------------------------- the rule, per selector

def _shipped_product_cfgs() -> list[ProductConfig]:
    """One product config per product class the shipped worlds author, plus a
    plain `GenericProduct` built here."""
    by_class: dict[str, ProductConfig] = {}
    for path in (DEFAULT_CONFIG, FIXTURE, V0_CONFIG):
        cfg, _ = load_config(path)
        for _, p in _product_cfgs(cfg):
            by_class.setdefault(p.product_class, p)
    by_class.setdefault("GenericProduct", ProductConfig(
        product_id="product_of_the_test", product_label="Product of the test",
        product_class="GenericProduct"))
    return list(by_class.values())


SELECTORS = {
    # Plain string order puts an upper-case role before a lower-case one.
    "role_m_product": {"product_id": "bound_m"},
    "Role_Z_agent_and_product": {"agent_id": "some_vendor", "product_id": "bound_z"},
    "role_a_product": {"product_id": "bound_a"},
    "role_b_agent_only": {"agent_id": "some_vendor"},
    "role_c_local": {"local": True},
    "role_d_context": {"product_id": CONTEXT_REF_PREFIX + "instrument"},
}
EXPECTED_FROM_SELECTORS = [
    {"role": "Role_Z_agent_and_product", "product_id": "bound_z"},
    {"role": "role_a_product", "product_id": "bound_a"},
    {"role": "role_m_product", "product_id": "bound_m"},
]


def test_every_product_class_applies_the_same_rule():
    """Spec 52, sentence by sentence, on a product of every class: a selector
    with a product id is carried, with or without an agent; an agent alone, a
    local sink and a context reference are omitted; the order is role
    ascending in plain string order."""
    cfgs = _shipped_product_cfgs()
    built = [_built(_with_bindings(cfg, SELECTORS)) for cfg in cfgs]
    for product in built:
        snap = product.snapshot()
        assert snap[FIELD] == EXPECTED_FROM_SELECTORS, type(product).__name__
        assert product.bound_products() == EXPECTED_FROM_SELECTORS
    # Every class of the module that writes its own snapshot is among them, so
    # no subclass builds an entry without the field.
    own_snapshot = {
        cls for cls in vars(product_module).values()
        if isinstance(cls, type) and issubclass(cls, GenericProduct) and "snapshot" in vars(cls)}
    assert own_snapshot <= {type(p) for p in built}
    assert len({type(p) for p in built}) > 1


def test_product_binding_no_product_is_empty_on_every_class():
    """Spec 52: "It is empty when the product binds no product": no bindings
    object, an empty one, and one naming only agents, a local sink and a
    context reference."""
    no_product = {k: v for k, v in SELECTORS.items()
                  if {"role": k, "product_id": v.get("product_id")} not in EXPECTED_FROM_SELECTORS}
    assert set(no_product) == {"role_b_agent_only", "role_c_local", "role_d_context"}
    for cfg in _shipped_product_cfgs():
        bare = ProductConfig.model_validate(
            {**cfg.model_dump(), "pipeline_role_bindings": None})
        for candidate in (bare, _with_bindings(cfg, {}), _with_bindings(cfg, no_product)):
            snap = _built(candidate).snapshot()
            assert FIELD in snap
            assert snap[FIELD] == []


def test_bound_products_is_a_fresh_serialisable_value_each_time(default_world):
    """Two snapshots carry equal, separate arrays; changing one changes neither
    the product nor the next snapshot. The value survives JSON unchanged."""
    cfg, eng = default_world
    expected = _authored(cfg)
    first, second = eng.build_snapshot(), eng.build_snapshot()
    assert _bound(first) == _bound(second) == expected
    for key, rows in _bound(first).items():
        assert json.loads(json.dumps(rows)) == expected[key], key
    bindings_before = {(vid, p.product_id): copy.deepcopy(p.pipeline_role_bindings)
                       for vid, p in _product_cfgs(cfg)}
    for key, rows in _bound(first).items():
        assert rows is not _bound(second)[key], key
        for a, b in zip(rows, _bound(second)[key]):
            assert a is not b, key
        for element in rows:
            element["product_id"] = "changed_by_the_test"
            element["role"] = "changed_by_the_test"
        rows.append({"role": "added_by_the_test", "product_id": "added_by_the_test"})
    assert _bound(second) == expected
    assert _bound(eng.build_snapshot()) == expected
    for vendor_id, vendor in eng.model.vendors.items():
        for product_id, product in vendor.products.items():
            assert product.cfg_role_bindings == bindings_before[(vendor_id, product_id)]


# ---------------------------------------------------------------- where it is served

async def test_state_snapshot_and_restart_snapshot_carry_bound_products():
    """Spec 52: each `state_snapshot` product entry carries the field; the
    snapshot embedded in `world_restarted` is the same snapshot shape. It is
    the same array after ticks have run as at tick 0."""
    cfg, _ = load_config(DEFAULT_CONFIG)
    expected = _authored(cfg)
    eng = _engine_for(DEFAULT_CONFIG)
    events = await _run_ticks(eng, 2)
    snapshots = [e["data"] for e in events if e["event"] == "state_snapshot"]
    assert len(snapshots) == 2
    for snap in snapshots:
        assert _bound(snap) == expected

    q = eng.subscribe()
    result = await eng.reload_config()
    assert result["accepted"] is True
    seen: list[dict] = []
    while not q.empty():
        seen.append(q.get_nowait())
    eng.unsubscribe(q)
    restarted = [e["data"] for e in seen if e["event"] == "world_restarted"]
    assert len(restarted) == 1
    assert _bound(restarted[0]["snapshot"]) == expected
    after = [e["data"] for e in seen if e["event"] == "state_snapshot"]
    assert after and all(_bound(snap) == expected for snap in after)


def test_get_snapshot_carries_bound_products():
    """`GET /snapshot` returns the field on every product entry, as JSON."""
    cfg, _ = load_config(server.CONFIG_PATH)
    expected = _authored(cfg)
    assert any(expected.values())
    saved_engine = server._engine
    saved_warnings = list(server._config_warnings)
    try:
        with TestClient(server.app) as client:
            response = client.get("/snapshot")
            assert response.status_code == 200
            snap = response.json()
    finally:
        server._engine = saved_engine
        server._config_warnings[:] = saved_warnings
    assert _bound(snap) == expected
    for entry in _entries(snap).values():
        assert all(set(element) == {"role", "product_id"} for element in entry[FIELD])


# ---------------------------------------------------------------- observability only

def _comparable(events: list[dict]) -> list[dict]:
    """The stream of a run without its wall-clock values and without the
    field under test."""
    out = copy.deepcopy(events)
    for envelope in out:
        data = envelope["data"]
        for key in WALL_CLOCK_KEYS:
            data.pop(key, None)
        snaps = [data] if envelope["event"] == "state_snapshot" else []
        for snap in snaps:
            for entry in _entries(snap).values():
                del entry[FIELD]
    return out


async def test_no_outcome_depends_on_bound_products(monkeypatch):
    """Spec 52: "It does not change routing, settlement or any other
    simulation outcome." The same world run with the field emptied, and with
    it naming a product that does not exist, emits the same stream: every
    event, every `seq`, every snapshot value but the field itself."""
    ticks = 3

    async def run() -> list[dict]:
        return _comparable(await _run_ticks(_engine_for(DEFAULT_CONFIG), ticks))

    baseline = await run()
    committed = [e for e in baseline if e["event"] == "tick_committed"]
    assert len(committed) == ticks
    # The run moves money through bound products, so a dependency would show.
    assert any(e["event"] == "value_transfer_event" for e in baseline)
    assert any(e["event"] == "settlement_resolution_event" for e in baseline)
    assert await run() == baseline, "the run is not repeatable; the comparison below means nothing"

    monkeypatch.setattr(GenericProduct, "bound_products", lambda self: [])
    assert await run() == baseline
    monkeypatch.setattr(GenericProduct, "bound_products", lambda self: [
        {"role": "role_of_the_test", "product_id": "product_that_does_not_exist"}])
    assert await run() == baseline


def test_only_the_product_snapshot_names_bound_products():
    """Nothing in the engine reads the field: the one module that names it is
    the product module that writes it. The TUI ignores it (spec 52)."""
    naming = sorted(
        path.relative_to(ROOT).as_posix()
        for folder in ("engine", "client")
        for path in (ROOT / folder).rglob("*.py")
        if FIELD in path.read_text(encoding="utf-8"))
    assert naming == ["engine/agents/product.py"]
    # In that module: the method, and its one use in `snapshot`.
    source = (ROOT / "engine" / "agents" / "product.py").read_text(encoding="utf-8")
    uses = [line.strip() for line in source.splitlines()
            if FIELD in line and not line.strip().startswith("#")]
    assert len(uses) == 2, uses
    assert uses[0].startswith(f"def {FIELD}(self)"), uses
    assert uses[1] == f'"{FIELD}": self.{FIELD}(),', uses
