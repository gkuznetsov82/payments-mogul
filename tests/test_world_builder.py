"""World Builder service tests (spec 74 §Acceptance criteria, spec 75 §P1/P2).

Covers:
- valid config -> /validate passes with no errors
- invalid config -> deterministic stable diagnostics
- /normalize -> deterministic byte-stable output for same input
- normalized output round-trips through canonical loader
- /analyze -> nodes + edges + unresolved refs

Reuses tests/fixtures/v3_pipeline_full.yaml (and configs/* invalid samples)
to avoid forking validation rules.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from engine import yamlio
from fastapi.testclient import TestClient

from engine.world_builder.analyze import PipelineAggregate, analyze_yaml_string
from engine.world_builder.normalize import normalize_yaml_string
from engine.world_builder.service import app
from engine.world_builder.validation import validate_yaml_string


REPO_ROOT = Path(__file__).parent.parent
FIXTURES = REPO_ROOT / "tests" / "fixtures"
CONFIGS = REPO_ROOT / "configs"

VALID_V3 = FIXTURES / "v3_pipeline_full.yaml"
VALID_V0 = CONFIGS / "prototype_v0.yaml"
INVALID_SCENARIO = CONFIGS / "invalid_scenario_id.yaml"
INVALID_METHOD_ORDER = CONFIGS / "invalid_method_order.yaml"


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


# -----------------------------------------------------------------------------
# /validate
# -----------------------------------------------------------------------------


def test_validate_valid_v3_pipeline_full(client: TestClient) -> None:
    body = VALID_V3.read_text(encoding="utf-8")
    r = client.post("/validate", json={"yaml_text": body})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["valid"] is True, rep
    assert rep["errors"] == []
    assert rep["schema_version"] == "v0"
    assert rep["pipeline_schema_version"] == "v3_runtime"
    assert rep["summary"]["scenario_id"] == "prototype_vendor_pop_v1"
    assert rep["summary"]["pipeline_profile_count"] >= 1


def test_validate_valid_v0_config(client: TestClient) -> None:
    body = VALID_V0.read_text(encoding="utf-8")
    r = client.post("/validate", json={"yaml_text": body})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["valid"] is True
    assert rep["schema_version"] == "v0"


def test_validate_invalid_scenario_returns_stable_code(client: TestClient) -> None:
    body = INVALID_SCENARIO.read_text(encoding="utf-8")
    r = client.post("/validate", json={"yaml_text": body})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["valid"] is False
    codes = {e["code"] for e in rep["errors"]}
    assert "E_SCENARIO_ID_UNSUPPORTED" in codes


def test_validate_invalid_method_order_returns_stable_code(client: TestClient) -> None:
    body = INVALID_METHOD_ORDER.read_text(encoding="utf-8")
    r = client.post("/validate", json={"yaml_text": body})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["valid"] is False
    codes = {e["code"] for e in rep["errors"]}
    assert "E_METHOD_ORDER_INVALID" in codes


def test_validate_yaml_parse_error(client: TestClient) -> None:
    bad = "scenario: { id: bad\n  not_yaml: ["
    r = client.post("/validate", json={"yaml_text": bad})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["valid"] is False
    codes = {e["code"] for e in rep["errors"]}
    assert "E_YAML_PARSE" in codes


def test_validate_empty_yaml(client: TestClient) -> None:
    r = client.post("/validate", json={"yaml_text": ""})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["valid"] is False
    assert rep["errors"][0]["code"] == "E_YAML_EMPTY"


def test_validate_top_level_not_mapping(client: TestClient) -> None:
    r = client.post("/validate", json={"yaml_text": "- item1\n- item2\n"})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["valid"] is False
    assert rep["errors"][0]["code"] == "E_YAML_TOPLEVEL_NOT_MAPPING"


def test_validate_pop_count_invalid_returns_diagnostic(client: TestClient) -> None:
    body = VALID_V0.read_text(encoding="utf-8").replace(
        "pop_count: 10000", "pop_count: -5"
    )
    r = client.post("/validate", json={"yaml_text": body})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["valid"] is False
    codes = {e["code"] for e in rep["errors"]}
    assert "E_POP_COUNT_INVALID" in codes


def test_validate_invalid_diagnostic_is_deterministic() -> None:
    """Same invalid input must produce the same diagnostic envelope each run."""
    body = INVALID_METHOD_ORDER.read_text(encoding="utf-8")
    rep_a = validate_yaml_string(body).to_dict()
    rep_b = validate_yaml_string(body).to_dict()
    assert rep_a == rep_b


def test_validate_accepts_raw_yaml_body(client: TestClient) -> None:
    """Spec 74 §UX: raw YAML content should also work for non-browser clients."""
    body = VALID_V0.read_text(encoding="utf-8")
    r = client.post("/validate", content=body, headers={"Content-Type": "text/yaml"})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["valid"] is True


# -----------------------------------------------------------------------------
# /normalize
# -----------------------------------------------------------------------------


def test_normalize_returns_yaml_for_valid_input(client: TestClient) -> None:
    body = VALID_V3.read_text(encoding="utf-8")
    r = client.post("/normalize", json={"yaml_text": body})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["valid"] is True
    assert isinstance(rep["normalized_yaml"], str) and rep["normalized_yaml"]
    assert rep["revalidates"] is True


def test_normalize_is_deterministic() -> None:
    """Same input -> same normalized output (spec 74 §Normalization ownership,
    spec 75 §P1 acceptance: byte-stable normalization)."""
    body = VALID_V3.read_text(encoding="utf-8")
    a = normalize_yaml_string(body)
    b = normalize_yaml_string(body)
    assert a.normalized_yaml == b.normalized_yaml
    assert a.normalized_yaml is not None


def test_normalize_reorders_vendors_by_id() -> None:
    """Canonical ordering: vendor_agents are sorted by vendor_id."""
    body = VALID_V3.read_text(encoding="utf-8")
    rep = normalize_yaml_string(body)
    parsed = yamlio.load(rep.normalized_yaml)
    vendor_ids = [v["vendor_id"] for v in parsed["world"]["vendor_agents"]]
    assert vendor_ids == sorted(vendor_ids), vendor_ids


def test_normalize_top_level_key_order() -> None:
    """Top-level keys appear in the canonical order defined by the normalizer."""
    body = VALID_V3.read_text(encoding="utf-8")
    rep = normalize_yaml_string(body)
    parsed = yamlio.load(rep.normalized_yaml)
    keys = list(parsed.keys())
    # config_version is always first; scenario before simulation; world before
    # control_defaults; pipeline appears before world per canonical order.
    assert keys[0] == "config_version"
    assert keys.index("scenario") < keys.index("simulation")
    assert keys.index("world") < keys.index("control_defaults")
    if "pipeline" in keys and "world" in keys:
        assert keys.index("pipeline") < keys.index("world")


def test_normalize_round_trips_through_loader() -> None:
    """Normalized output must re-validate (spec 74 §Acceptance criteria)."""
    from engine.config.loader import load_config_from_string

    body = VALID_V3.read_text(encoding="utf-8")
    rep = normalize_yaml_string(body)
    cfg, _ = load_config_from_string(rep.normalized_yaml)
    assert cfg.scenario.id == "prototype_vendor_pop_v1"


def test_normalize_invalid_returns_no_yaml(client: TestClient) -> None:
    body = INVALID_METHOD_ORDER.read_text(encoding="utf-8")
    r = client.post("/normalize", json={"yaml_text": body})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["valid"] is False
    assert rep["normalized_yaml"] is None
    codes = {e["code"] for e in rep["errors"]}
    assert "E_METHOD_ORDER_INVALID" in codes


def test_normalize_double_pass_is_idempotent() -> None:
    """Normalizing already-normalized output must produce the same bytes."""
    body = VALID_V3.read_text(encoding="utf-8")
    once = normalize_yaml_string(body)
    twice = normalize_yaml_string(once.normalized_yaml)
    assert once.normalized_yaml == twice.normalized_yaml


# -----------------------------------------------------------------------------
# /analyze
# -----------------------------------------------------------------------------


def test_analyze_returns_nodes_and_edges(client: TestClient) -> None:
    body = VALID_V3.read_text(encoding="utf-8")
    r = client.post("/analyze", json={"yaml_text": body})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["valid"] is True
    g = rep["graph"]
    kinds = {n["kind"] for n in g["nodes"]}
    assert {"vendor", "product", "pop"}.issubset(kinds)
    # v3 fixture binds pipeline profiles, so we expect them in the graph.
    assert "pipeline_profile" in kinds
    edge_kinds = {e["kind"] for e in g["edges"]}
    assert "owns" in edge_kinds
    assert "linked_to" in edge_kinds
    assert "binds_profile" in edge_kinds
    assert rep["unresolved_refs"] == []


def test_analyze_unresolved_link_target() -> None:
    """If a pop links to an unknown product, /analyze must surface unresolved refs
    even though parse-level YAML is fine."""
    body = VALID_V0.read_text(encoding="utf-8").replace(
        'product_id: "prod_prepaid_alpha"\n          known: true',
        'product_id: "prod_does_not_exist"\n          known: true',
        1,  # only the link reference, not the product definition
    )
    rep = analyze_yaml_string(body)
    # Validation should fail with E_LINK_TARGET_MISSING from the loader, AND
    # the analyzer should also surface the unresolved ref in its graph view.
    assert rep.valid is False
    codes_in_unresolved = {d.code for d in rep.unresolved_refs}
    assert "E_LINK_TARGET_MISSING" in codes_in_unresolved


def test_analyze_partial_graph_for_invalid_input() -> None:
    """Even when validation fails, structural graph must still render
    (spec 74 §Failure behavior, spec 75 §P2)."""
    body = INVALID_METHOD_ORDER.read_text(encoding="utf-8")
    rep = analyze_yaml_string(body)
    assert rep.valid is False
    assert any(n.kind == "vendor" for n in rep.nodes)
    assert any(n.kind == "pop" for n in rep.nodes)
    assert any(e.kind == "owns" for e in rep.edges)


def test_analyze_yaml_parse_error_is_graceful() -> None:
    """Parse errors must not crash the analyzer (spec 74 §Failure behavior)."""
    rep = analyze_yaml_string("scenario: { id: bad\n  not_yaml: [")
    assert rep.valid is False
    assert rep.errors[0].code == "E_YAML_PARSE"
    assert rep.nodes == []
    assert rep.edges == []


def test_analyze_unresolved_pipeline_profile_ref(client: TestClient) -> None:
    """Pipeline profile reference to undefined ID is surfaced as unresolved."""
    body = VALID_V3.read_text(encoding="utf-8").replace(
        'pipeline_profile_id: "prepaid_card_pipeline"',
        'pipeline_profile_id: "missing_profile_id"',
        1,
    )
    r = client.post("/analyze", json={"yaml_text": body})
    assert r.status_code == 200, r.text
    rep = r.json()
    codes = {d["code"] for d in rep["unresolved_refs"]}
    assert "E_PIPELINE_PROFILE_NOT_FOUND" in codes


# -----------------------------------------------------------------------------
# /health (sanity)
# -----------------------------------------------------------------------------


def test_health(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["binding_level"] == "v0_viewer"
    assert "v3_runtime" in body["supported_pipeline_schema_versions"]


def test_index_serves_ui_scaffold(client: TestClient) -> None:
    r = client.get("/")
    assert r.status_code == 200
    # Should serve the React SPA index.html (or a JSON pointer when ui dir
    # is absent in this checkout) — both shapes are acceptable for spec 75 §P0.
    body = r.text
    body_lower = body.lower()
    assert (
        "world builder" in body_lower            # SPA <title>
        or "world_builder" in body_lower         # JSON pointer fallback
        or "world-builder" in body_lower
    )


def test_static_assets_are_served(client: TestClient) -> None:
    """The mounted /ui/ static asset directory must serve the built bundle so
    the SPA loads correctly when behind the FastAPI service (spec 74)."""
    # The Vite build emits hashed asset filenames; we just probe the directory
    # listing endpoint indirectly by hitting the index and confirming it
    # references the /assets/ subpath.
    r = client.get("/")
    assert r.status_code == 200
    if "<div id=\"root\">" in r.text:
        # SPA build is present; assets/ should be linked.
        assert "/assets/" in r.text


# -----------------------------------------------------------------------------
# Analyzer: composite identity for duplicate product_ids (spec 40 §pipeline_role_bindings)
# -----------------------------------------------------------------------------


_DUPLICATE_PRODUCT_IDS_YAML = """
config_version: "v0"

scenario:
  id: "prototype_vendor_pop_v1"
  seed: 1
  market_id: "market_test"

simulation:
  tick_wall_clock_base_ms: 0
  debug_history_max_ticks: 30
  debug_history_default_ticks: 7
  intake_window_ms: 1
  agent_method_order: ["Onboard", "Transact"]
  agent_iteration_policy: "stable_sorted_ids"
  count_rounding_mode: "half_up"
  amount_scale_dp: 2
  amount_rounding_mode: "half_up"

world:
  vendor_agents:
    - vendor_id: "vendor_a"
      vendor_label: "Vendor A"
      operational: true
      products:
        - product_id: "prod_shared"
          product_label: "A's prod_shared"
          product_class: "GenericProduct"
        - product_id: "prod_a_caller"
          product_label: "A caller"
          product_class: "GenericProduct"
    - vendor_id: "vendor_b"
      vendor_label: "Vendor B"
      operational: true
      products:
        - product_id: "prod_shared"
          product_label: "B's prod_shared"
          product_class: "GenericProduct"

  pops:
    - pop_id: "pop_main"
      pop_label: "Main"
      pop_count: 1000
      daily_onboard: 0.01
      daily_active: 0.10
      daily_transact_amount: 10.0
      spending_needs:
        - { geography: "domestic", category: "grocery", presence: "in_person", share: 1.0, avg_ticket: 10.0 }
      own_funds:
        opening_amount: 100.0
        daily_income: 10.0
      product_links:
        - vendor_id: "vendor_a"
          product_id: "prod_a_caller"
          known: true
          onboarded_count: 0

control_defaults:
  accepting_onboard: true
  accepting_transact: true
"""


def _inject_role_binding(yaml_text: str, binding_yaml: str) -> str:
    """Add a pipeline_role_bindings block to vendor_a.prod_a_caller for tests."""
    needle = (
        '          product_label: "A caller"\n'
        '          product_class: "GenericProduct"\n'
    )
    return yaml_text.replace(needle, needle + binding_yaml)


def test_analyzer_duplicate_product_id_alone_is_ambiguous() -> None:
    """If two vendors define the same product_id, a `{ product_id: X }` selector
    alone cannot resolve a unique target — analyzer must surface
    E_ROLE_TARGET_PRODUCT_AMBIGUOUS rather than silently picking one."""
    binding = (
        "          pipeline_role_bindings:\n"
        "            entity_roles:\n"
        "              partner: { product_id: 'prod_shared' }\n"
    )
    body = _inject_role_binding(_DUPLICATE_PRODUCT_IDS_YAML, binding)
    rep = analyze_yaml_string(body)
    codes = {d.code for d in rep.unresolved_refs}
    assert "E_ROLE_TARGET_PRODUCT_AMBIGUOUS" in codes
    # The role-binding edge MUST NOT have been emitted because the target was
    # ambiguous — otherwise the UI would point at the wrong product.
    role_edges = [e for e in rep.edges if e.kind == "role_binding"]
    assert role_edges == [], f"unexpected role_binding edges: {role_edges}"


def test_analyzer_composite_identity_resolves_correctly() -> None:
    """`{ agent_id, product_id }` form must always pin the exact product node,
    even when the same product_id exists on another vendor."""
    binding = (
        "          pipeline_role_bindings:\n"
        "            entity_roles:\n"
        "              partner: { agent_id: 'vendor_b', product_id: 'prod_shared' }\n"
    )
    body = _inject_role_binding(_DUPLICATE_PRODUCT_IDS_YAML, binding)
    rep = analyze_yaml_string(body)
    role_edges = [e for e in rep.edges if e.kind == "role_binding"]
    assert len(role_edges) == 1, role_edges
    edge = role_edges[0]
    assert edge.source == "product:vendor_a/prod_a_caller"
    # Critical: edge resolves to vendor_b's prod_shared, NOT vendor_a's.
    assert edge.target == "product:vendor_b/prod_shared", (
        "composite identity must pin the target to the agent that owns the product"
    )
    # No ambiguity diagnostic when both fields are provided.
    codes = {d.code for d in rep.unresolved_refs}
    assert "E_ROLE_TARGET_PRODUCT_AMBIGUOUS" not in codes


def test_analyzer_composite_identity_missing_pair_is_unresolved() -> None:
    """If the (agent, product) pair doesn't exist (agent owns product, but not
    THIS product), analyzer must flag E_ROLE_TARGET_PRODUCT_MISSING."""
    binding = (
        "          pipeline_role_bindings:\n"
        "            entity_roles:\n"
        "              partner: { agent_id: 'vendor_a', product_id: 'prod_shared_typo' }\n"
    )
    body = _inject_role_binding(_DUPLICATE_PRODUCT_IDS_YAML, binding)
    rep = analyze_yaml_string(body)
    codes = {d.code for d in rep.unresolved_refs}
    assert "E_ROLE_TARGET_PRODUCT_MISSING" in codes


def test_analyzer_unique_product_id_still_resolves_with_short_form() -> None:
    """Backwards-compatible: when the product_id is unique across vendors, the
    short `{ product_id: X }` form still resolves to its single owner."""
    # Drop the duplicate by removing vendor_b's prod_shared.
    body = _DUPLICATE_PRODUCT_IDS_YAML.replace(
        "    - vendor_id: \"vendor_b\"\n"
        "      vendor_label: \"Vendor B\"\n"
        "      operational: true\n"
        "      products:\n"
        "        - product_id: \"prod_shared\"\n"
        "          product_label: \"B's prod_shared\"\n"
        "          product_class: \"GenericProduct\"\n",
        "",
    )
    binding = (
        "          pipeline_role_bindings:\n"
        "            entity_roles:\n"
        "              partner: { product_id: 'prod_shared' }\n"
    )
    body = _inject_role_binding(body, binding)
    rep = analyze_yaml_string(body)
    role_edges = [e for e in rep.edges if e.kind == "role_binding"]
    assert len(role_edges) == 1
    assert role_edges[0].target == "product:vendor_a/prod_shared"


# -----------------------------------------------------------------------------
# Diagnostic graph-target hints (spec 74 §UI diagnostics-to-node linking)
# -----------------------------------------------------------------------------


def test_analyzer_unresolved_diagnostics_carry_node_id() -> None:
    """For analyzer-emitted unresolved refs, the originating node id must be
    attached so the UI can focus/highlight it on click. When no graph context
    exists, the field is None and UI must show the explicit fallback state."""
    binding = (
        "          pipeline_role_bindings:\n"
        "            entity_roles:\n"
        "              partner: { product_id: 'prod_shared' }\n"
    )
    body = _inject_role_binding(_DUPLICATE_PRODUCT_IDS_YAML, binding)
    rep = analyze_yaml_string(body)
    diag = next(
        d for d in rep.unresolved_refs if d.code == "E_ROLE_TARGET_PRODUCT_AMBIGUOUS"
    )
    assert diag.node_id == "product:vendor_a/prod_a_caller"


def test_diagnostic_section_is_derived_from_path() -> None:
    """Diagnostic.to_dict backfills `section` from `path` so the UI section
    navigator can group/filter consistently."""
    body = INVALID_METHOD_ORDER.read_text(encoding="utf-8")
    rep = validate_yaml_string(body).to_dict()
    err = rep["errors"][0]
    # invalid_method_order.yaml triggers a simulation.* path.
    assert err["section"] == "simulation"


# -----------------------------------------------------------------------------
# Visual chain traceability for v3 fixture (spec 74 §Acceptance criteria)
# -----------------------------------------------------------------------------


# -----------------------------------------------------------------------------
# Pipeline aggregate scope + cross-pipeline edges (spec 74 §Pipeline scope UX,
# §Pipeline visibility completeness, §Cross-pipeline connectivity)
# -----------------------------------------------------------------------------


V3_RUNTIME_EXAMPLE = REPO_ROOT / "configs" / "prototype_v3_runtime_example.yaml"


def test_analyze_returns_pipeline_aggregate(client: TestClient) -> None:
    body = V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8")
    r = client.post("/analyze", json={"yaml_text": body})
    assert r.status_code == 200, r.text
    rep = r.json()
    agg = rep.get("pipeline_aggregate")
    assert agg is not None, "aggregate scope should be emitted"
    summary = agg["summary"]
    assert summary["profile_count"] == 7
    # All ADR-0005 profiles are present in the aggregate (Stage 3 adds the funding rail).
    assert set(agg["profiles"]) == {
        "card_acceptance_pipeline",
        "acquiring_pipeline",
        "scheme_access_pipeline",
        "processor_services_pipeline",
        "prepaid_card_pipeline",
        "funding_rail_pipeline",
        # ADR-0008: the custodian's profile.
        "custodian_deposit_pipeline",
    }
    # Aggregate node count is the union over per-profile views.
    per_profile_total = sum(len(v["nodes"]) for v in rep["pipeline_views"])
    assert len(agg["nodes"]) <= per_profile_total
    assert len(agg["nodes"]) >= summary["intent_count"] + summary["fee_count"]


def test_aggregate_scope_includes_union_of_postings_transfers_fees_demands() -> None:
    """Aggregate must surface every posting/transfer/fee/demand defined across
    profiles (spec 74 §Pipeline visibility completeness)."""
    body = V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8")
    rep = analyze_yaml_string(body)
    agg = rep.pipeline_aggregate
    assert agg is not None
    kinds = {n.kind for n in agg.nodes}
    for required in (
        "pv_posting",
        "pv_transfer",
        "pv_fee",
        "pv_settlement_demand",
        "pv_intent",
        "pv_outgoing_intent",
        "pv_ledger",
        "pv_container",
    ):
        assert required in kinds, f"aggregate must include kind {required}"
    # Counts roughly match per-profile total.
    posting_count = sum(int(v.summary.get("posting_count", 0)) for v in rep.pipeline_views)
    transfer_count = sum(int(v.summary.get("transfer_count", 0)) for v in rep.pipeline_views)
    assert sum(1 for n in agg.nodes if n.kind == "pv_posting") == posting_count
    assert sum(1 for n in agg.nodes if n.kind == "pv_transfer") == transfer_count


def test_posting_and_transfer_have_trigger_lineage_edges() -> None:
    """Spec 74 §Pipeline visibility completeness: postings/transfers must be
    traceable from triggers to rule nodes to ledger/container endpoints."""
    body = V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8")
    rep = analyze_yaml_string(body)
    prepaid = next(v for v in rep.pipeline_views if v.profile_id == "prepaid_card_pipeline")
    posts = [n for n in prepaid.nodes if n.kind == "pv_posting"]
    assert posts, "expected posting rules in prepaid"
    for posting in posts:
        # There must be at least one pv_triggers_posting edge into this rule.
        trig_edges = [
            e for e in prepaid.edges
            if e.kind == "pv_triggers_posting" and e.target == posting.id
        ]
        assert trig_edges, f"posting {posting.id} missing trigger lineage edge"

    transfers = [n for n in prepaid.nodes if n.kind == "pv_transfer"]
    assert transfers, "expected transfer rules in prepaid"
    for transfer in transfers:
        trig_edges = [
            e for e in prepaid.edges
            if e.kind == "pv_triggers_transfer" and e.target == transfer.id
        ]
        assert trig_edges, f"transfer {transfer.id} missing trigger lineage edge"


def test_cross_pipeline_edges_for_vendor_to_scheme_and_processor() -> None:
    """Stage 1 topology: the acquirer emits Purchase-Clearing-Scheme and the
    scheme emits Purchase-Clearing-Processor; those become triggers in the
    scheme/processor sink profiles. Aggregate scope must surface a
    pv_cross_pipeline edge for each."""
    body = V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8")
    rep = analyze_yaml_string(body)
    agg = rep.pipeline_aggregate
    assert agg is not None
    cross = [e for e in agg.edges if e.kind == "pv_cross_pipeline"]
    assert cross, "expected at least one cross-pipeline edge"

    target_profiles = {str(e.attrs.get("target_profile_id")) for e in cross}
    assert "scheme_access_pipeline" in target_profiles
    assert "processor_services_pipeline" in target_profiles


def test_cross_pipeline_edge_target_metadata_present() -> None:
    """Each cross-pipeline edge must carry the navigation metadata the UI
    needs: target_profile_id, target_node_id, target_instance_id. A trigger
    bridge names its trigger; a claim end (ADR-0008) names the mirrored edge
    kind, the claim and the custodian role instead."""
    body = V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8")
    rep = analyze_yaml_string(body)
    cross = [e for e in (rep.pipeline_aggregate or PipelineAggregate()).edges
             if e.kind == "pv_cross_pipeline"]
    assert cross
    for e in cross:
        assert e.attrs.get("target_profile_id"), e
        assert e.attrs.get("target_node_id"), e
        # target_instance_id is `vendor_id/product_id` for the resolved owner.
        instance = e.attrs.get("target_instance_id")
        assert instance and "/" in str(instance), e
        assert e.attrs.get("source_profile_id"), e
        if e.attrs.get("relation") is None:
            assert e.attrs.get("trigger_id"), e
        else:
            assert e.attrs.get("claim_ref"), e
            assert e.attrs.get("custodian_role"), e
    assert any(e.attrs.get("relation") is None for e in cross)
    assert any(e.attrs.get("relation") is not None for e in cross)


def test_cross_pipeline_edges_are_deterministic_across_runs() -> None:
    """Same input must produce identical cross-pipeline edges (spec 74 §Preserve
    deterministic output ordering)."""
    body = V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8")
    a = analyze_yaml_string(body).to_dict()
    b = analyze_yaml_string(body).to_dict()
    assert a["pipeline_aggregate"] == b["pipeline_aggregate"]


# -----------------------------------------------------------------------------
# Pipeline drill-down (spec 74 §Pipeline drill-down)
# -----------------------------------------------------------------------------


def test_analyze_returns_pipeline_views_for_v3_fixture(client: TestClient) -> None:
    body = VALID_V3.read_text(encoding="utf-8")
    r = client.post("/analyze", json={"yaml_text": body})
    assert r.status_code == 200, r.text
    rep = r.json()
    views = rep.get("pipeline_views")
    assert isinstance(views, list) and len(views) >= 1
    by_id = {v["profile_id"]: v for v in views}
    # Stage 1 fixture: channel, acquirer, scheme, processor and issuer profiles.
    assert "prepaid_card_pipeline" in by_id
    assert "card_acceptance_pipeline" in by_id
    prepaid = by_id["prepaid_card_pipeline"]
    channel = by_id["card_acceptance_pipeline"]
    # Issuer stage nodes must include ledgers, containers, postings, transfers.
    node_kinds = {n["kind"] for n in prepaid["nodes"]}
    assert "pv_ledger" in node_kinds
    assert "pv_container" in node_kinds
    assert "pv_posting" in node_kinds
    assert "pv_transfer" in node_kinds
    # The channel view carries the routing of the Pop-emitted roots.
    assert "pv_intent" in {n["kind"] for n in channel["nodes"]}
    assert "pv_routes_to" in {e["kind"] for e in channel["edges"]}
    # Issuer stage edges must include posting flow and transfer flow.
    edge_kinds = {e["kind"] for e in prepaid["edges"]}
    assert "pv_posts_from" in edge_kinds or "pv_posts_to" in edge_kinds
    assert "pv_transfer_from" in edge_kinds and "pv_transfer_to" in edge_kinds


def test_pipeline_view_contains_full_intent_to_destination_chain() -> None:
    """For each transaction_intent in the channel profile we must be able to
    follow intent -> destination -> outgoing_intent in the drill-down."""
    body = VALID_V3.read_text(encoding="utf-8")
    rep = analyze_yaml_string(body)
    channel = next(v for v in rep.pipeline_views if v.profile_id == "card_acceptance_pipeline")
    # Pick the Spend root.
    intent_node = next(
        n for n in channel.nodes
        if n.kind == "pv_intent" and n.label == "Spend"
    )
    routes = [e for e in channel.edges if e.kind == "pv_routes_to" and e.source == intent_node.id]
    assert len(routes) >= 1, "Spend must route to the acquirer"
    # Each destination should emit an outgoing_intent stage node.
    for r in routes:
        emits = [
            e for e in channel.edges if e.kind == "pv_emits" and e.source == r.target
        ]
        assert emits, f"destination {r.target} must emit an outgoing-intent node"


def test_pipeline_view_sink_profile_links_fees_to_upstream_outgoing() -> None:
    """Sink profiles' fees trigger on the upstream profile's outgoing intent
    ids; the drill-down must surface those as synthetic outgoing-intent nodes
    so traceability isn't broken across profile boundaries."""
    body = VALID_V3.read_text(encoding="utf-8")
    rep = analyze_yaml_string(body)
    scheme = next(
        v for v in rep.pipeline_views if v.profile_id == "scheme_access_pipeline"
    )
    # The fee triggers on Transact-Purchase-Clearing-Scheme, which is defined
    # in the prepaid profile, not in scheme. The view must still show it.
    has_external_intent = any(
        n.kind == "pv_outgoing_intent" and bool(n.attrs.get("external"))
        for n in scheme.nodes
    )
    assert has_external_intent, "scheme profile must surface its external trigger"


# -----------------------------------------------------------------------------
# Diagnostic edge_id + graph_view hints (spec 74 §Diagnostic routing)
# -----------------------------------------------------------------------------


def test_diagnostic_graph_view_pipeline_for_pipeline_path(client: TestClient) -> None:
    """Diagnostics whose path is rooted in the pipeline section must hint
    `graph_view = "pipeline"` so the UI flips to drill-down on click."""
    body = VALID_V3.read_text(encoding="utf-8").replace(
        "pipeline_schema_version: \"v3_runtime\"",
        "pipeline_schema_version: \"v9_unknown\"",
    )
    r = client.post("/validate", json={"yaml_text": body})
    rep = r.json()
    pipeline_diags = [e for e in rep["errors"] if e.get("section") == "pipeline"]
    assert pipeline_diags, "expected at least one pipeline-section diagnostic"
    assert all(d.get("graph_view") == "pipeline" for d in pipeline_diags)


def test_diagnostic_graph_view_topology_for_world_path() -> None:
    """World/region/calendar-rooted diagnostics route to the topology view."""
    body = VALID_V0.read_text(encoding="utf-8").replace("pop_count: 10000", "pop_count: -5")
    rep = validate_yaml_string(body)
    serialized = rep.to_dict()
    world_diags = [d for d in serialized["errors"] if d.get("section") == "world"]
    assert world_diags
    assert all(d.get("graph_view") == "topology" for d in world_diags)


def test_diagnostic_no_graph_view_for_non_graph_sections() -> None:
    """Simulation/scenario diagnostics have no natural graph view; the UI
    must render the 'no graph target' fallback."""
    body = INVALID_METHOD_ORDER.read_text(encoding="utf-8")
    rep = validate_yaml_string(body).to_dict()
    err = rep["errors"][0]
    assert err["section"] == "simulation"
    assert err["graph_view"] is None


def test_v3_fixture_visual_chain_pop_to_profile() -> None:
    """At least one full visual chain pop -> product_link -> product ->
    pipeline_profile must be traceable in the analyze graph for the v3 fixture
    (spec 74 §Acceptance: "Topology view shows all key entity classes and
    references", spec 75 §P2 acceptance: traceability)."""
    body = VALID_V3.read_text(encoding="utf-8")
    rep = analyze_yaml_string(body)
    nodes_by_id = {n.id: n for n in rep.nodes}

    pop_nodes = [n for n in rep.nodes if n.kind == "pop"]
    assert pop_nodes, "no pop nodes in v3 fixture"

    found_chain = False
    for pop in pop_nodes:
        # pop -> product (linked_to)
        link_edges = [
            e for e in rep.edges if e.kind == "linked_to" and e.source == pop.id
        ]
        for le in link_edges:
            product = nodes_by_id.get(le.target)
            if product is None or product.kind != "product":
                continue
            # product -> pipeline_profile (binds_profile)
            prof_edges = [
                e for e in rep.edges
                if e.kind == "binds_profile" and e.source == product.id
            ]
            for pe in prof_edges:
                profile = nodes_by_id.get(pe.target)
                if profile is not None and profile.kind == "pipeline_profile":
                    found_chain = True
                    break
            if found_chain:
                break
        if found_chain:
            break

    assert found_chain, (
        "v3 fixture must allow visual tracing of at least one "
        "pop -> product_link -> product -> pipeline_profile chain"
    )


# -----------------------------------------------------------------------------
# Money storage (ADR-0008, spec 40 §Money storage; spec 74 §Acceptance:
# "Topology view shows all key entity classes and references from input",
# "Posting and transfer rules are traceable from triggers to rule nodes to
# ledger/container endpoints").
#
# The tests find custodians by product class and claims by what the config
# authors; they name no id of the shipped world.
# -----------------------------------------------------------------------------


CUSTODIAN_CLASS = "CustodianProduct"
HOLDER_PLACEHOLDER = "{ctx.holder}"

# Edge kinds that end a rule at a container, by the side of the rule they are on.
SOURCE_SIDE = ("pv_transfer_from", "pv_pays_from")
DESTINATION_SIDE = ("pv_transfer_to",)


def _products(cfg: dict) -> list[tuple[str, dict]]:
    return [
        (v["vendor_id"], p)
        for v in cfg["world"]["vendor_agents"]
        for p in v.get("products") or []
    ]


def _custodians(cfg: dict) -> list[tuple[str, dict]]:
    return [(vid, p) for vid, p in _products(cfg) if p.get("product_class") == CUSTODIAN_CLASS]


def _deposit_container_node_ids(cfg: dict) -> set[str]:
    """Stage-node ids of every custodian's context-scoped deposit container."""
    profiles = {p["pipeline_profile_id"]: p for p in cfg["pipeline"]["pipeline_profiles"]}
    ids: set[str] = set()
    for _vid, product in _custodians(cfg):
        profile = profiles[product["pipeline_profile_id"]]
        for c in profile.get("value_container_construction") or []:
            if HOLDER_PLACEHOLDER in c.get("path_pattern", ""):
                ids.add(f"pv:{profile['pipeline_profile_id']}:container:{c['container_ref']}")
    return ids


def _relation(edge) -> str:
    """The container-edge kind an edge stands for: its own kind, or the
    mirrored kind a cross-pipeline claim edge carries."""
    return str(edge.attrs.get("relation") or edge.kind)


def _claim_edges(agg, node_id: str, relation: str, claim: dict, deposit_ids: set[str]) -> list:
    """Edges of `relation` between a rule node and a deposit container that
    carry the authored claim."""
    out = []
    for e in agg.edges:
        if _relation(e) != relation or node_id not in (e.source, e.target):
            continue
        other = e.target if e.source == node_id else e.source
        container_is_source = relation in SOURCE_SIDE
        if (e.source == other) != container_is_source:
            continue
        if (other in deposit_ids
                and e.attrs.get("claim_ref") == claim["claim_ref"]
                and e.attrs.get("custodian_role") == claim["custodian_role"]):
            out.append(e)
    return out


def test_default_world_holders_are_connected_to_their_custodian() -> None:
    """A product's `claims[]` and a Pop's `own_funds.custodian_product` are
    edges to the custodian product, and the custodian shows its opening rows."""
    body = V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8")
    cfg = yamlio.load(body)
    rep = analyze_yaml_string(body)
    assert rep.unresolved_refs == []
    nodes_by_id = {n.id: n for n in rep.nodes}
    custodian_ids = {
        n.id for n in rep.nodes
        if n.kind == "product" and n.attrs.get("product_class") == CUSTODIAN_CLASS
    }
    assert custodian_ids == {
        f"product:{vid}/{p['product_id']}" for vid, p in _custodians(cfg)
    } and custodian_ids
    claim_edges = [e for e in rep.edges if e.kind == "holds_claim_at"]
    assert all(e.target in custodian_ids for e in claim_edges)

    # Every authored product claim is one edge that names the claim.
    holders = [(vid, p) for vid, p in _products(cfg) if p.get("claims")]
    assert holders, "the default world authors issuer claims"
    for vid, product in holders:
        source = f"product:{vid}/{product['product_id']}"
        assert nodes_by_id[source].attrs["claims"] == product["claims"]
        assert nodes_by_id[source].attrs["settlement_claim_ref"] == product["settlement_claim_ref"]
        assert nodes_by_id[source].attrs["fee_claim_ref"] == product["fee_claim_ref"]
        for claim in product["claims"]:
            matches = [
                e for e in claim_edges
                if e.source == source
                and e.attrs["claim_ref"] == claim["claim_ref"]
                and e.attrs["custodian_role"] == claim["custodian_role"]
            ]
            assert len(matches) == 1, (source, claim)
            # `settlement_claim_ref` / `fee_claim_ref` are objects
            # `{custodian_role, claim_ref}`: the edge of the claim they name.
            assert matches[0].attrs["settlement_claim"] == (claim == product["settlement_claim_ref"])
            assert matches[0].attrs["fee_claim"] == (claim == product["fee_claim_ref"])
        assert sum(1 for e in claim_edges if e.source == source and e.attrs["settlement_claim"]) == 1
        assert sum(1 for e in claim_edges if e.source == source and e.attrs["fee_claim"]) == 1

    # Every banked Pop is one edge to the custodian it names.
    banked = [p for p in cfg["world"]["pops"] if (p.get("own_funds") or {}).get("custodian_product")]
    assert banked, "the default world banks its Pop"
    for pop in banked:
        ref = pop["own_funds"]["custodian_product"]
        matches = [e for e in claim_edges if e.source == f"pop:{pop['pop_id']}"]
        assert len(matches) == 1
        assert matches[0].target == f"product:{ref['vendor_id']}/{ref['product_id']}"
        assert matches[0].attrs["claim_ref"] == pop["own_funds"]["claim_ref"]
        assert matches[0].attrs["cash_share"] == pop["own_funds"]["cash_share"]
        assert nodes_by_id[f"pop:{pop['pop_id']}"].attrs["custodian_product"] == ref

    # Opening rows are on the custodian, and each one is the opening amount of
    # the holder's edge.
    assert len(claim_edges) == sum(len(p["claims"]) for _v, p in holders) + len(banked)
    for vid, custodian in _custodians(cfg):
        node = nodes_by_id[f"product:{vid}/{custodian['product_id']}"]
        rows = custodian["deposit_opening_balances"]
        assert rows and node.attrs["deposit_opening_balances"] == rows
        for row in rows:
            holder_edges = [
                e for e in claim_edges
                if e.target == node.id
                and e.source.split(":", 1)[1].split("/")[-1] == row["holder_id"]
                and e.attrs["claim_ref"] == row["claim_ref"]
            ]
            assert len(holder_edges) == 1, row
            assert holder_edges[0].attrs["opening_amount"] == row["opening_amount"]


def test_default_world_claim_ends_reach_the_custodian_deposit_container() -> None:
    """Every claim end of a transfer rule, a payment policy and a ledger map is
    an edge to the deposit container of the custodian its role resolves to,
    and the edge carries the claim."""
    body = V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8")
    cfg = yamlio.load(body)
    rep = analyze_yaml_string(body)
    agg = rep.pipeline_aggregate
    assert agg is not None
    deposit_ids = _deposit_container_node_ids(cfg)
    assert deposit_ids and deposit_ids <= {n.id for n in agg.nodes}

    seen: dict[str, int] = {}
    for view in rep.pipeline_views:
        for node in view.nodes:
            ends = []
            if node.kind == "pv_transfer":
                ends = [("pv_transfer_from", node.attrs.get("source_claim")),
                        ("pv_transfer_to", node.attrs.get("destination_claim"))]
            elif node.kind == "pv_settlement_policy":
                ends = [("pv_pays_from", node.attrs.get("source_claim"))]
            for relation, claim in ends:
                if not claim:
                    continue
                assert _claim_edges(agg, node.id, relation, claim, deposit_ids), (node.id, relation)
                seen[relation] = seen.get(relation, 0) + 1
    for profile in cfg["pipeline"]["pipeline_profiles"]:
        for entry in profile.get("ledger_value_container_map") or []:
            if "claim_ref" not in entry:
                continue
            ledger_id = f"pv:{profile['pipeline_profile_id']}:ledger:{entry['ledger_ref']}"
            edges = _claim_edges(agg, ledger_id, "pv_maps_to_container", entry, deposit_ids)
            assert edges, ledger_id
            assert edges[0].attrs["mapping_mode"] == entry["mapping_mode"]
            seen["pv_maps_to_container"] = seen.get("pv_maps_to_container", 0) + 1
    # The default world authors each of the four kinds of claim end.
    assert set(seen) == {
        "pv_transfer_from", "pv_transfer_to", "pv_pays_from", "pv_maps_to_container"}

    # The deposit container shows the opening rows of its custodian.
    rows = [r for _vid, c in _custodians(cfg) for r in c["deposit_opening_balances"]]
    shown = [
        {k: v for k, v in row.items() if k != "custodian_instance"}
        for n in agg.nodes if n.id in deposit_ids
        for row in n.attrs["deposit_opening_balances"]
    ]
    assert shown == rows


@pytest.mark.parametrize("config_path", [V3_RUNTIME_EXAMPLE, VALID_V3], ids=["default", "fixture"])
def test_no_transfer_rule_or_payment_policy_is_left_dangling(config_path: Path) -> None:
    """Spec 74 §Acceptance: every asset-transfer rule has an edge on its
    source side and on its destination side, and every payment policy has
    the edge it pays from, whether the end is a container or a claim."""
    body = config_path.read_text(encoding="utf-8")
    cfg = yamlio.load(body)
    rep = analyze_yaml_string(body)
    agg = rep.pipeline_aggregate
    assert agg is not None
    issuer_profiles = {p["pipeline_profile_id"] for _vid, p in _products(cfg) if p.get("claims")}
    assert issuer_profiles
    checked: set[str] = set()
    for view in rep.pipeline_views:
        for node in view.nodes:
            if node.attrs.get("stub_for_profile_id"):
                continue
            into = {_relation(e) for e in agg.edges if e.target == node.id}
            out_of = {_relation(e) for e in agg.edges if e.source == node.id}
            if node.kind == "pv_transfer":
                assert "pv_transfer_from" in into, f"{node.id} has no source end"
                assert "pv_transfer_to" in out_of, f"{node.id} has no destination end"
                checked.add(view.profile_id)
            elif node.kind == "pv_settlement_policy":
                assert "pv_pays_from" in into, f"{node.id} pays from nothing"
                checked.add(view.profile_id)
    assert issuer_profiles <= checked


def test_issuer_drill_down_shows_its_claim_edges_with_both_endpoints() -> None:
    """In single-profile scope a claim edge is a cross-pipeline edge whose far
    end is a jump stub for the custodian's profile."""
    body = V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8")
    cfg = yamlio.load(body)
    rep = analyze_yaml_string(body)
    profiles_by_product = {
        (vid, p["product_id"]): p["pipeline_profile_id"] for vid, p in _products(cfg)}
    custodian_profiles = {p["pipeline_profile_id"] for _vid, p in _custodians(cfg)}
    deposit_ids = _deposit_container_node_ids(cfg)
    issuer_profiles = {p["pipeline_profile_id"] for _vid, p in _products(cfg) if p.get("claims")}
    for view in rep.pipeline_views:
        ids = {n.id for n in view.nodes}
        assert all(e.source in ids and e.target in ids for e in view.edges), view.profile_id
        if view.profile_id not in issuer_profiles:
            continue
        claim_edges = [e for e in view.edges if e.attrs.get("claim_ref")]
        assert claim_edges
        for e in claim_edges:
            assert e.kind == "pv_cross_pipeline"
            assert {e.attrs["source_profile_id"], e.attrs["target_profile_id"]} == {
                view.profile_id, *custodian_profiles}
            # Instances are the holders and custodians the roles resolved to.
            for instance in e.attrs["holder_instances"]:
                assert profiles_by_product[tuple(instance.split("/"))] == view.profile_id
            for instance in e.attrs["custodian_instances"]:
                assert profiles_by_product[tuple(instance.split("/"))] in custodian_profiles
        stubs = [n for n in view.nodes if n.id in deposit_ids]
        assert stubs and all(
            n.attrs.get("stub_for_profile_id") in custodian_profiles for n in stubs)


def test_claim_end_that_resolves_to_no_custodian_is_an_unresolved_ref() -> None:
    """Rebinding an issuer's custodian role to a product that is not a
    custodian, and pointing a Pop at a custodian that does not exist, leaves
    no claim edge for them and reports each with the loader's code."""
    cfg = yamlio.load(V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8"))
    vid, issuer = next((vid, p) for vid, p in _products(cfg) if p.get("claims"))
    role = issuer["claims"][0]["custodian_role"]
    issuer["pipeline_role_bindings"]["entity_roles"][role] = {
        "agent_id": vid, "product_id": issuer["product_id"]}
    pop = next(p for p in cfg["world"]["pops"] if (p.get("own_funds") or {}).get("custodian_product"))
    pop["own_funds"]["custodian_product"] = {"vendor_id": vid, "product_id": "no_such_product"}

    rep = analyze_yaml_string(yamlio.dump(cfg))
    issuer_node = f"product:{vid}/{issuer['product_id']}"
    assert not [e for e in rep.edges
                if e.kind == "holds_claim_at" and e.source in (issuer_node, f"pop:{pop['pop_id']}")]
    by_code: dict[str, list] = {}
    for d in rep.unresolved_refs:
        by_code.setdefault(d.code, []).append(d)
    assert "E_CLAIM_REF_INVALID" not in by_code
    assert {d.node_id for d in by_code["E_CLAIM_CUSTODIAN_INVALID"]} == {issuer_node}
    assert len(by_code["E_CLAIM_CUSTODIAN_INVALID"]) == len(issuer["claims"])
    assert [d.node_id for d in by_code["E_CUSTODIAN_INVALID"]] == [f"pop:{pop['pop_id']}"]
    # One diagnostic per claim end of the issuer's profile, on its rule node.
    profile_id = issuer["pipeline_profile_id"]
    stage_ids = {n.id for v in rep.pipeline_views if v.profile_id == profile_id for n in v.nodes}
    ends = by_code["E_CLAIM_SOURCE_INVALID"]
    assert ends and all(d.node_id in stage_ids for d in ends)
    assert all(d.to_dict()["graph_view"] == "pipeline" for d in ends)
    # The other issuers of the profile still resolve, and name only themselves.
    agg = rep.pipeline_aggregate
    assert agg is not None
    remaining = [e for e in agg.edges if e.attrs.get("claim_ref")]
    assert remaining
    assert all(f"{vid}/{issuer['product_id']}" not in e.attrs["holder_instances"] for e in remaining)


def _non_string_pop_custodian(cfg: dict, bad_vendor, bad_product) -> None:
    pop = next(p for p in cfg["world"]["pops"] if (p.get("own_funds") or {}).get("custodian_product"))
    pop["own_funds"]["custodian_product"] = {"vendor_id": bad_vendor, "product_id": bad_product}


def _non_string_claims(cfg: dict, bad_vendor, bad_product) -> None:
    for _, product in _products(cfg):
        for claim in product.get("claims") or []:
            claim["custodian_role"], claim["claim_ref"] = bad_vendor, bad_product


def _non_string_opening_rows(cfg: dict, bad_vendor, bad_product) -> None:
    for _, product in _products(cfg):
        for row in product.get("deposit_opening_balances") or []:
            row["holder_id"], row["claim_ref"] = bad_vendor, bad_product


def _non_string_claim_ends(cfg: dict, bad_vendor, bad_product) -> None:
    for profile in cfg["pipeline"]["pipeline_profiles"]:
        for rule in profile.get("asset_transfer_rules") or []:
            for key in ("source_claim", "destination_claim"):
                if rule.get(key):
                    rule[key] = {"custodian_role": bad_vendor, "claim_ref": bad_product}
        for policy in profile.get("settlement_payment_policies") or []:
            if policy.get("source_claim"):
                policy["source_claim"] = {"custodian_role": bad_vendor, "claim_ref": bad_product}
        for entry in profile.get("ledger_value_container_map") or []:
            if entry.get("claim_ref"):
                entry["custodian_role"], entry["claim_ref"] = bad_vendor, bad_product


@pytest.mark.parametrize("mutate", [
    _non_string_pop_custodian, _non_string_claims, _non_string_opening_rows, _non_string_claim_ends,
], ids=lambda m: m.__name__)
def test_analyze_reports_money_storage_ids_that_are_not_strings(mutate) -> None:
    """A list or a mapping where an id belongs is an authoring error the
    report carries; the money-storage passes of the graph do not raise on it
    (spec 74 §Failure behavior: a degraded view, not an exception)."""
    cfg = yamlio.load(V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8"))
    mutate(cfg, ["a"], {"b": 1})
    rep = analyze_yaml_string(yamlio.dump(cfg))
    assert rep.valid is False and rep.errors
    assert rep.nodes and rep.pipeline_views
    if mutate is _non_string_pop_custodian:
        pop = next(p for p in cfg["world"]["pops"] if (p.get("own_funds") or {}).get("custodian_product"))
        node = f"pop:{pop['pop_id']}"
        assert not [e for e in rep.edges if e.kind == "holds_claim_at" and e.source == node]
        assert [d.node_id for d in rep.unresolved_refs if d.code == "E_CUSTODIAN_INVALID"] == [node]


@pytest.mark.parametrize("bad", [7, 1.5, True, "x"])
def test_analyze_reports_claims_that_are_not_a_list(bad) -> None:
    """The same for `claims` authored as a scalar: a report, not an exception."""
    cfg = yamlio.load(V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8"))
    product = next(p for v in cfg["world"]["vendor_agents"] for p in v["products"] if p.get("claims"))
    product["claims"] = bad
    rep = analyze_yaml_string(yamlio.dump(cfg))
    assert rep.valid is False and rep.errors and rep.nodes


_TWO_CUSTODIANS = """
world:
  vendor_agents:
    - vendor_id: "v_one"
      products:
        - product_id: "holder_one"
          product_class: "GenericProduct"
          pipeline_profile_id: "holder_profile"
          pipeline_role_bindings:
            entity_roles:
              my_bank: { product_id: "safe_a" }
    - vendor_id: "v_two"
      products:
        - product_id: "holder_two"
          product_class: "GenericProduct"
          pipeline_profile_id: "holder_profile"
          pipeline_role_bindings:
            entity_roles:
              my_bank: { agent_id: "v_b", product_id: "safe" }
    - vendor_id: "v_a"
      products:
        - product_id: "safe_a"
          product_class: "CustodianProduct"
          pipeline_profile_id: "profile_a"
        # Not a custodian, with the id the second holder's bank has elsewhere.
        - product_id: "safe"
          product_class: "GenericProduct"
          pipeline_profile_id: "profile_a"
    - vendor_id: "v_b"
      products:
        - product_id: "safe"
          product_class: "CustodianProduct"
          pipeline_profile_id: "profile_b"
          pipeline_role_bindings:
            entity_roles:
              me: { agent_id: "v_b", product_id: "safe" }
pipeline:
  pipeline_profiles:
    - pipeline_profile_id: "holder_profile"
      settlement_payment_policies:
        - applies_to_category: "fee"
          source_claim: { custodian_role: "my_bank", claim_ref: "ops" }
    - pipeline_profile_id: "profile_a"
      value_container_construction:
        - container_ref: "cash_a"
          path_pattern: "[Container][{product_role}][Cash]"
        - container_ref: "rows_a"
          path_pattern: "[Container][{product_role}][Deposit][{ctx.holder}]"
    - pipeline_profile_id: "profile_b"
      value_container_construction:
        - container_ref: "rows_b"
          path_pattern: "[Container][{product_role}][Deposit][{ctx.holder}]"
      asset_transfer_rules:
        - trigger_id: "sweep"
          source_claim: { custodian_role: "me", claim_ref: "house" }
          destination_container_ref: "rows_b"
"""


def test_claim_ends_resolve_per_holder_through_role_bindings_and_class() -> None:
    """Two holders share one profile and bind its custodian role to different
    custodians: the policy reaches each custodian's own deposit container. A
    custodian that holds a claim at itself gets an ordinary in-profile edge."""
    rep = analyze_yaml_string(_TWO_CUSTODIANS)
    agg = rep.pipeline_aggregate
    assert agg is not None
    assert [d for d in rep.unresolved_refs if d.code == "E_CLAIM_SOURCE_INVALID"] == []
    policy = "pv:holder_profile:policy:fee"
    pays = {e.source: e for e in agg.edges if e.target == policy}
    assert set(pays) == {
        "pv:profile_a:container:rows_a", "pv:profile_b:container:rows_b"}
    for container, holder, custodian in (
        ("pv:profile_a:container:rows_a", "v_one/holder_one", "v_a/safe_a"),
        ("pv:profile_b:container:rows_b", "v_two/holder_two", "v_b/safe"),
    ):
        edge = pays[container]
        assert edge.kind == "pv_cross_pipeline"
        assert edge.attrs["relation"] == "pv_pays_from"
        assert edge.attrs["claim_ref"] == "ops"
        assert edge.attrs["holder_instances"] == [holder]
        assert edge.attrs["custodian_instances"] == [custodian]
        assert edge.attrs["target_instance_id"] == holder
    # The cash container of a custodian is not a deposit container.
    assert not [e for e in agg.edges if "pv:profile_a:container:cash_a" in (e.source, e.target)]

    # Holder and custodian in one profile: the mirrored kind, inside the view.
    view_b = next(v for v in rep.pipeline_views if v.profile_id == "profile_b")
    own = [e for e in view_b.edges if e.kind == "pv_transfer_from"]
    assert len(own) == 1
    assert (own[0].source, own[0].target) == (
        "pv:profile_b:container:rows_b", "pv:profile_b:transfer:0")
    assert own[0].attrs["claim_ref"] == "house" and own[0].attrs["trigger_id"] == "sweep"
    assert own[0] in agg.edges


# -----------------------------------------------------------------------------
# ADR-0008 delivery-review fixes (decisions 75, 76, 78, 80): the builder
# reports the loader's codes, and analysis never raises on the new shapes.
# The mutations name nothing of the shipped world: they find products by
# class and by what they author.
# -----------------------------------------------------------------------------

def _holders(cfg: dict) -> list[dict]:
    return [p for _, p in _products(cfg) if p.get("settlement_claim_ref") or p.get("fee_claim_ref")]


def _holder(cfg: dict) -> dict:
    return _holders(cfg)[0]


def _profile_of(cfg: dict, product: dict) -> dict:
    return next(p for p in cfg["pipeline"]["pipeline_profiles"]
                if p["pipeline_profile_id"] == product["pipeline_profile_id"])


def _plain_product(cfg: dict) -> dict:
    """A product that is neither a custodian nor an instrument with balances,
    and whose profile already builds a container."""
    return next(p for _, p in _products(cfg)
                if p.get("product_class") != CUSTODIAN_CLASS and not p.get("balance_container_ref")
                and _profile_of(cfg, p).get("value_container_construction"))


def _wb_settlement_ref_bare_string(cfg: dict) -> None:
    holder = _holder(cfg)
    holder["settlement_claim_ref"] = holder["settlement_claim_ref"]["claim_ref"]


def _wb_fee_ref_bare_string(cfg: dict) -> None:
    holder = _holder(cfg)
    holder["fee_claim_ref"] = holder["fee_claim_ref"]["claim_ref"]


def _wb_settlement_ref_a_list(cfg: dict) -> None:
    ref = _holder(cfg)["settlement_claim_ref"]
    _holder(cfg)["settlement_claim_ref"] = [ref["custodian_role"], ref["claim_ref"]]


def _wb_fee_ref_a_number(cfg: dict) -> None:
    _holder(cfg)["fee_claim_ref"] = 7


def _wb_settlement_ref_not_in_claims(cfg: dict) -> None:
    _holder(cfg)["settlement_claim_ref"]["claim_ref"] = "no_such_claim"


def _wb_fee_ref_without_a_role(cfg: dict) -> None:
    del _holder(cfg)["fee_claim_ref"]["custodian_role"]


def _wb_ctx_in_claims(cfg: dict) -> None:
    _holder(cfg)["claims"][0]["custodian_role"] = "ctx.origin"


def _wb_ctx_in_settlement_ref(cfg: dict) -> None:
    _holder(cfg)["settlement_claim_ref"]["custodian_role"] = "ctx.instrument.correspondent_product"


def _wb_ctx_in_fee_ref(cfg: dict) -> None:
    _holder(cfg)["fee_claim_ref"]["custodian_role"] = "load_payer"


def _claim_end(cfg: dict, section: str, key: str) -> dict:
    return next(entry[key] for entry in _profile_of(cfg, _holder(cfg))[section] if entry.get(key))


def _wb_ctx_in_policy_source_claim(cfg: dict) -> None:
    _claim_end(cfg, "settlement_payment_policies", "source_claim")["custodian_role"] = "ctx.pop"


def _wb_ctx_in_rule_source_claim(cfg: dict) -> None:
    _claim_end(cfg, "asset_transfer_rules", "source_claim")["custodian_role"] = "ctx.upstream"


def _wb_ctx_in_rule_destination_claim(cfg: dict) -> None:
    _claim_end(cfg, "asset_transfer_rules", "destination_claim")["custodian_role"] = "ctx.origin"


def _wb_ctx_in_ledger_map(cfg: dict) -> None:
    entry = next(m for m in _profile_of(cfg, _holder(cfg))["ledger_value_container_map"]
                 if m.get("custodian_role"))
    entry["custodian_role"] = "ctx.instrument"


def _wb_holder_container_on_a_plain_product(cfg: dict) -> None:
    _profile_of(cfg, _plain_product(cfg))["value_container_construction"].append(
        {"container_ref": "per_holder", "path_pattern": "[Container][Held][" + HOLDER_PLACEHOLDER + "]"})


def _wb_claim_at_an_unbound_role(cfg: dict) -> None:
    _holder(cfg)["claims"].append({"claim_ref": "reserves", "custodian_role": "no_such_role"})


def _wb_claim_at_a_role_that_is_no_custodian(cfg: dict) -> None:
    holder = _holder(cfg)
    roles = holder["pipeline_role_bindings"]["entity_roles"]
    role = next(r for r, sel in roles.items()
                if sel.get("product_id") and sel["product_id"] not in {p["product_id"] for _, p in _custodians(cfg)})
    holder["claims"].append({"claim_ref": "reserves", "custodian_role": role})


def _opening_row(cfg: dict) -> dict:
    return _custodians(cfg)[0][1]["deposit_opening_balances"][0]


def _wb_opening_row_without_a_currency(cfg: dict) -> None:
    del _opening_row(cfg)["currency"]


def _wb_opening_row_in_another_currency(cfg: dict) -> None:
    _opening_row(cfg)["currency"] = "EUR" if cfg["money"]["default_currency"] != "EUR" else "USD"


def _wb_opening_row_currency_not_a_code(cfg: dict) -> None:
    _opening_row(cfg)["currency"] = ["USD"]


def _wb_opening_rows_on_a_non_custodian(cfg: dict) -> None:
    _plain_product(cfg)["deposit_opening_balances"] = [dict(_opening_row(cfg))]


def _wb_opening_rows_nested_in_the_bindings(cfg: dict) -> None:
    bank = _custodians(cfg)[0][1]
    bank["pipeline_role_bindings"]["deposit_opening_balances"] = bank.pop("deposit_opening_balances")


def _wb_cash_only_pop_with_an_opening_row(cfg: dict) -> None:
    pop = next(p for p in cfg["world"]["pops"] if (p.get("own_funds") or {}).get("custodian_product"))
    assert any(r["holder_id"] == pop["pop_id"] for _, c in _custodians(cfg)
               for r in c["deposit_opening_balances"])
    pop["own_funds"]["cash_share"] = 1.0


def _wb_instrument_without_a_balance_container_on_a_holder_profile(cfg: dict) -> None:
    """ADR-0008 decision 84: the instrument names no balance container and
    its profile still declares the `{ctx.holder}` container."""
    card = next(p for _, p in _products(cfg) if p.get("balance_container_ref"))
    del card["balance_container_ref"]
    for pop in cfg["world"]["pops"]:
        for link in pop["product_links"]:
            if link["product_id"] == card["product_id"]:
                link["opening_balance"] = 0.0


def _wb_empty_opening_rows_on_a_non_custodian(cfg: dict) -> None:
    """Decision 91: the authored key, with an empty list."""
    _plain_product(cfg)["deposit_opening_balances"] = []


def _wb_creditor_without_a_receipt(cfg: dict) -> None:
    """Decision 85: the product issues fees and its profile names no receipt."""
    profile = _profile_of(cfg, _plain_product(cfg))
    assert profile["fee_sequences"] and profile["settlement_payment_policies"]
    profile["settlement_payment_policies"] = []


def _wb_side_naming_a_vendor_with_two_products(cfg: dict) -> None:
    """Decision 86: the vendor of a product that names itself by agent only
    on a settlement demand gains a second product."""
    plain = _plain_product(cfg)
    vendor = next(v for v in cfg["world"]["vendor_agents"] if plain in v["products"])
    roles = plain["pipeline_role_bindings"]["entity_roles"]
    by_agent = {r for r, sel in roles.items() if sel.get("agent_id") == vendor["vendor_id"]}
    assert any(d["creditor_role"] in by_agent or d["debtor_role"] in by_agent
               for seq in _profile_of(cfg, plain)["settlement_demand_sequences"]
               for d in seq["settlement_demands"])
    twin = yamlio.load(yamlio.dump(plain))
    twin["product_id"] = plain["product_id"] + "_2"
    vendor["products"].append(twin)


def _instrument_with_balances(cfg: dict) -> dict:
    return next(p for _, p in _products(cfg) if p.get("balance_container_ref"))


def _wb_customer_funds_ledger_without_a_holder(cfg: dict) -> None:
    """Decision 96: the `customer_funds` path keeps no row per holder."""
    profile = _profile_of(cfg, _instrument_with_balances(cfg))
    ledger, = [l for l in profile["ledger_construction"] if l["ledger_ref"] == "customer_funds"]
    assert "[{ctx.holder}]" in ledger["path_pattern"]
    ledger["path_pattern"] = ledger["path_pattern"].replace("[{ctx.holder}]", "")


def _wb_customer_funds_ledger_declared_again_without_a_holder(cfg: dict) -> None:
    """Decision 96: `customer_funds` declared a second time, product-wide.
    A posting reads the last path declared for a ref."""
    profile = _profile_of(cfg, _instrument_with_balances(cfg))
    ledger, = [l for l in profile["ledger_construction"] if l["ledger_ref"] == "customer_funds"]
    profile["ledger_construction"].append(
        {**ledger, "path_pattern": ledger["path_pattern"].replace("[{ctx.holder}]", "")})


def _wb_no_posting_that_credits_a_paid_load(cfg: dict) -> None:
    """Decision 96: no posting on `sd_load_rail_to_issuer` credits `customer_funds`."""
    profile = _profile_of(cfg, _instrument_with_balances(cfg))
    kept = [r for r in profile["posting_rules"] if r["trigger_id"] != "sd_load_rail_to_issuer"]
    assert len(kept) == len(profile["posting_rules"]) - 1
    profile["posting_rules"] = kept


def _wb_side_naming_a_product_its_vendor_does_not_own(cfg: dict) -> None:
    """Decision 101: the role a product names itself by on its fees is bound
    to its own vendor together with a product of another vendor."""
    plain = _plain_product(cfg)
    vendor = next(v for v in cfg["world"]["vendor_agents"] if plain in v["products"])
    fee = _profile_of(cfg, plain)["fee_sequences"][0]["fees"][0]
    other = next(p["product_id"] for vid, p in _products(cfg) if vid != vendor["vendor_id"])
    plain["pipeline_role_bindings"]["entity_roles"][fee["beneficiary_role"]] = {
        "agent_id": vendor["vendor_id"], "product_id": other}
    fee.pop("beneficiary_product_role", None)


def _wb_payable_fee_with_no_payer(cfg: dict) -> None:
    """Decision 101: a payable fee authors no `payer_role` and its product
    binds no role of that name."""
    plain = _plain_product(cfg)
    fee = _profile_of(cfg, plain)["fee_sequences"][0]["fees"][0]
    assert not fee.get("non_payable_statement")
    assert "payer_role" not in plain["pipeline_role_bindings"]["entity_roles"]
    del fee["payer_role"]


def _wb_posting_on_an_unknown_trigger(cfg: dict) -> None:
    """Decision 102."""
    profile = _profile_of(cfg, _instrument_with_balances(cfg))
    profile["posting_rules"].append({**profile["posting_rules"][0], "trigger_id": "no_such_trigger"})


def _wb_asset_transfer_on_an_unknown_trigger(cfg: dict) -> None:
    """Decision 102."""
    profile = _profile_of(cfg, _instrument_with_balances(cfg))
    profile["asset_transfer_rules"].append(
        {**profile["asset_transfer_rules"][0], "trigger_id": "no_such_trigger"})


def _wb_settlement_demand_on_an_unknown_trigger(cfg: dict) -> None:
    """Spec 50 §Money storage, validation order: the code of a
    settlement-demand trigger that matches nothing."""
    profile = _profile_of(cfg, _instrument_with_balances(cfg))
    demand = profile["settlement_demand_sequences"][0]["settlement_demands"][0]
    demand["trigger_ids"] = ["no_such_trigger"]


def _wb_claim_end_with_a_container_too(cfg: dict) -> None:
    """Spec 50 `E_CLAIM_SOURCE_INVALID`: one side of a rule names a claim
    and a container."""
    profile = _profile_of(cfg, _instrument_with_balances(cfg))
    rule = next(r for r in profile["asset_transfer_rules"] if "source_claim" in r)
    rule["source_container_ref"] = profile["value_container_construction"][0]["container_ref"]


def _wb_negative_opening_row(cfg: dict) -> None:
    """Decision 103: reported by the loader, after the currency of the rows."""
    _opening_row(cfg)["opening_amount"] = -1.0


DELIVERY_REVIEW_CASES = [
    ("E_CLAIM_REF_INVALID", _wb_settlement_ref_bare_string),
    ("E_CLAIM_REF_INVALID", _wb_fee_ref_bare_string),
    ("E_CLAIM_REF_INVALID", _wb_settlement_ref_a_list),
    ("E_CLAIM_REF_INVALID", _wb_fee_ref_a_number),
    ("E_CLAIM_REF_INVALID", _wb_settlement_ref_not_in_claims),
    ("E_CLAIM_REF_INVALID", _wb_fee_ref_without_a_role),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _wb_ctx_in_claims),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _wb_ctx_in_settlement_ref),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _wb_ctx_in_fee_ref),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _wb_ctx_in_policy_source_claim),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _wb_ctx_in_rule_source_claim),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _wb_ctx_in_rule_destination_claim),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _wb_ctx_in_ledger_map),
    ("E_HOLDER_CONTAINER_INVALID", _wb_holder_container_on_a_plain_product),
    ("E_CLAIM_CUSTODIAN_INVALID", _wb_claim_at_an_unbound_role),
    ("E_CLAIM_CUSTODIAN_INVALID", _wb_claim_at_a_role_that_is_no_custodian),
    ("E_CLAIM_OPENING_CURRENCY_INVALID", _wb_opening_row_without_a_currency),
    ("E_CLAIM_OPENING_CURRENCY_INVALID", _wb_opening_row_in_another_currency),
    ("E_CLAIM_OPENING_CURRENCY_INVALID", _wb_opening_row_currency_not_a_code),
    ("E_DEPOSIT_OPENING_INVALID", _wb_opening_rows_on_a_non_custodian),
    ("E_DEPOSIT_OPENING_INVALID", _wb_opening_rows_nested_in_the_bindings),
    ("E_POP_CLAIM_OPENING_INVALID", _wb_cash_only_pop_with_an_opening_row),
    ("E_HOLDER_CONTAINER_INVALID", _wb_instrument_without_a_balance_container_on_a_holder_profile),
    ("E_DEPOSIT_OPENING_INVALID", _wb_empty_opening_rows_on_a_non_custodian),
    ("E_CREDITOR_RECEIPT_MISSING", _wb_creditor_without_a_receipt),
    ("E_INVOICE_PARTY_PRODUCT_MISSING", _wb_side_naming_a_vendor_with_two_products),
    ("E_CUSTOMER_FUNDS_LEDGER_INVALID", _wb_customer_funds_ledger_without_a_holder),
    ("E_CUSTOMER_FUNDS_LEDGER_INVALID", _wb_customer_funds_ledger_declared_again_without_a_holder),
    ("E_CUSTOMER_FUNDS_LEDGER_INVALID", _wb_no_posting_that_credits_a_paid_load),
    ("E_INVOICE_PARTY_PRODUCT_INVALID", _wb_side_naming_a_product_its_vendor_does_not_own),
    ("E_FEE_PAYER_MISSING", _wb_payable_fee_with_no_payer),
    ("E_FEE_TRIGGER_UNKNOWN", _wb_posting_on_an_unknown_trigger),
    ("E_FEE_TRIGGER_UNKNOWN", _wb_asset_transfer_on_an_unknown_trigger),
    ("E_FEE_TRIGGER_UNKNOWN", _wb_settlement_demand_on_an_unknown_trigger),
    ("E_CLAIM_SOURCE_INVALID", _wb_claim_end_with_a_container_too),
    ("E_OPENING_BALANCE_NEGATIVE_FOR_NON_SINK", _wb_negative_opening_row),
]
_DELIVERY_REVIEW_IDS = [f"{c}:{m.__name__}" for c, m in DELIVERY_REVIEW_CASES]


@pytest.mark.parametrize("config_path", [V3_RUNTIME_EXAMPLE, VALID_V3], ids=["default", "fixture"])
def test_migrated_worlds_validate_normalize_and_analyze(client: TestClient, config_path: Path) -> None:
    """The shipped default config and the fixture, with `settlement_claim_ref`
    / `fee_claim_ref` as objects and a receipt for every fee creditor."""
    body = config_path.read_text(encoding="utf-8")
    validated = client.post("/validate", json={"yaml_text": body})
    assert validated.status_code == 200 and validated.json()["valid"] is True, validated.text
    assert validated.json()["errors"] == []
    normalized = client.post("/normalize", json={"yaml_text": body})
    assert normalized.status_code == 200 and normalized.json()["revalidates"] is True, normalized.text
    kept = yamlio.load(normalized.json()["normalized_yaml"])
    assert [(p["settlement_claim_ref"], p["fee_claim_ref"]) for p in _holders(kept)] == [
        (p["settlement_claim_ref"], p["fee_claim_ref"]) for p in _holders(yamlio.load(body))]
    # ADR-0008 decision 91: the key is a custodian's; normalize authors it nowhere else.
    assert {p["product_class"] for _, p in _products(kept) if "deposit_opening_balances" in p} == {
        CUSTODIAN_CLASS}
    analyzed = client.post("/analyze", json={"yaml_text": body})
    assert analyzed.status_code == 200, analyzed.text
    report = analyzed.json()
    assert report["valid"] is True and report["errors"] == [] and report["unresolved_refs"] == []
    nodes = {n["id"]: n for n in report["graph"]["nodes"]}
    cfg = yamlio.load(body)
    assert _holders(cfg)
    for vid, product in _products(cfg):
        node = nodes[f"product:{vid}/{product['product_id']}"]
        for key in ("settlement_claim_ref", "fee_claim_ref"):
            assert node["attrs"].get(key) == product.get(key)


@pytest.mark.parametrize("code,mutate", DELIVERY_REVIEW_CASES, ids=_DELIVERY_REVIEW_IDS)
def test_builder_reports_the_loader_code_for_each_delivery_review_error(
        client: TestClient, code: str, mutate) -> None:
    """validate, normalize and analyze answer with the code the loader
    raises, exactly; analyze still returns a graph."""
    from engine.config.loader import ConfigValidationError, load_config_from_string

    cfg = yamlio.load(V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8"))
    mutate(cfg)
    body = yamlio.dump(cfg)
    with pytest.raises(ConfigValidationError) as exc:
        load_config_from_string(body)
    assert exc.value.code == code, exc.value.message

    report = validate_yaml_string(body)
    assert report.valid is False
    assert [d.code for d in report.errors] == [code], [d.message for d in report.errors]
    over_http = client.post("/validate", json={"yaml_text": body})
    assert over_http.status_code == 200
    assert [d["code"] for d in over_http.json()["errors"]] == [code]

    normalized = client.post("/normalize", json={"yaml_text": body})
    assert normalized.status_code == 200
    assert normalized.json()["valid"] is False and normalized.json()["normalized_yaml"] is None
    assert [d["code"] for d in normalized.json()["errors"]] == [code]

    analyzed = client.post("/analyze", json={"yaml_text": body})
    assert analyzed.status_code == 200, analyzed.text
    assert analyzed.json()["valid"] is False
    assert [d["code"] for d in analyzed.json()["errors"]] == [code]
    assert analyzed.json()["graph"]["nodes"] and analyzed.json()["pipeline_views"]


@pytest.mark.parametrize("bad", [
    "settlement", ["correspondent_product", "settlement"], 7, 1.5, True,
    {}, {"claim_ref": "settlement"}, {"custodian_role": ["a"], "claim_ref": {"b": 1}},
    {"custodian_role": "correspondent_product", "claim_ref": None},
], ids=lambda b: type(b).__name__ + ":" + str(b)[:28])
@pytest.mark.parametrize("key", ["settlement_claim_ref", "fee_claim_ref"])
def test_analyze_reports_a_malformed_claim_ref_and_does_not_raise(key: str, bad) -> None:
    """Decision 76: anything but an object `{custodian_role, claim_ref}` that
    matches `claims[]` is `E_CLAIM_REF_INVALID` on the product's node. The
    graph is still built, with the holder's other claims connected."""
    cfg = yamlio.load(V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8"))
    vid, holder = next((v, p) for v, p in _products(cfg) if p.get(key))
    other_key = "fee_claim_ref" if key == "settlement_claim_ref" else "settlement_claim_ref"
    holder[key] = bad
    rep = analyze_yaml_string(yamlio.dump(cfg))
    node_id = f"product:{vid}/{holder['product_id']}"
    assert rep.valid is False and [d.code for d in rep.errors] == ["E_CLAIM_REF_INVALID"]
    assert rep.nodes and rep.pipeline_views
    flagged = [d for d in rep.unresolved_refs if d.node_id == node_id]
    assert [d.code for d in flagged] == ["E_CLAIM_REF_INVALID"]
    assert key in (flagged[0].path or "") or key in flagged[0].message
    edges = [e for e in rep.edges if e.kind == "holds_claim_at" and e.source == node_id]
    assert len(edges) == len(holder["claims"])
    marker = "settlement_claim" if key == "settlement_claim_ref" else "fee_claim"
    other_marker = "fee_claim" if marker == "settlement_claim" else "settlement_claim"
    assert not [e for e in edges if e.attrs.get(marker)]
    assert len([e for e in edges if e.attrs.get(other_marker)]) == 1
    assert holder[other_key]["claim_ref"] in {e.attrs["claim_ref"] for e in edges if e.attrs.get(other_marker)}


@pytest.mark.parametrize("mutate", [
    _wb_ctx_in_claims, _wb_ctx_in_settlement_ref, _wb_ctx_in_fee_ref,
], ids=lambda m: m.__name__)
def test_analyze_marks_a_context_reference_in_a_product_custodian_role(mutate) -> None:
    """Decision 75: the diagnostic sits on the product and carries the
    loader's code; no claim edge is drawn through a context reference."""
    cfg = yamlio.load(V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8"))
    mutate(cfg)
    vid, holder = next((v, p) for v, p in _products(cfg) if p is _holder(cfg))
    rep = analyze_yaml_string(yamlio.dump(cfg))
    node_id = f"product:{vid}/{holder['product_id']}"
    codes = [d.code for d in rep.unresolved_refs if d.node_id == node_id]
    assert "E_PIPELINE_CONTEXT_REF_INVALID" in codes
    assert "E_CLAIM_CUSTODIAN_INVALID" not in codes
    for edge in rep.edges:
        if edge.kind == "holds_claim_at":
            assert not str(edge.attrs.get("custodian_role", "")).startswith("ctx.")


@pytest.mark.parametrize("mutate", [
    _wb_ctx_in_policy_source_claim, _wb_ctx_in_rule_source_claim, _wb_ctx_in_rule_destination_claim,
], ids=lambda m: m.__name__)
def test_analyze_marks_a_context_reference_in_a_claim_end(mutate) -> None:
    cfg = yamlio.load(V3_RUNTIME_EXAMPLE.read_text(encoding="utf-8"))
    mutate(cfg)
    rep = analyze_yaml_string(yamlio.dump(cfg))
    profile_id = _holder(cfg)["pipeline_profile_id"]
    stage_ids = {n.id for v in rep.pipeline_views if v.profile_id == profile_id for n in v.nodes}
    flagged = [d for d in rep.unresolved_refs if d.code == "E_PIPELINE_CONTEXT_REF_INVALID"]
    assert flagged and all(d.node_id in stage_ids for d in flagged)
    assert [d for d in rep.unresolved_refs if d.code == "E_CLAIM_SOURCE_INVALID"] == []
