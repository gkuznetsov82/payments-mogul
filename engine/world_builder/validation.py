"""Canonical YAML validation for the World Builder service.

Wraps `engine.config.loader.load_config_from_string` so the builder uses the
same validation rules as runtime startup. Returns a structured envelope with
stable error/warning codes (spec 50, spec 74 §Validation ownership).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional

import yaml

from engine import yamlio
from pydantic import ValidationError

from engine.config.loader import (
    ConfigValidationError,
    ConfigWarning,
    load_config_from_string,
)
from engine.config.models import PrototypeConfig


@dataclass
class Diagnostic:
    code: str
    message: str
    path: Optional[str] = None
    severity: str = "error"  # "error" | "warning"
    # Optional graph-target hint for the World Builder UI: if set, the UI can
    # focus/highlight this node when the diagnostic is clicked. When unset,
    # the UI must show an explicit "no graph target" fallback (spec 74 §UI
    # diagnostics-to-node linking, spec 75 §P2).
    node_id: Optional[str] = None
    # Optional edge-target hint. Edges in the topology graph use synthetic
    # IDs of the form `e-<idx>-<src>-><tgt>-<kind>` (see frontend layout.ts);
    # in the pipeline drill-down view edges use `pe:<profile_id>:<descriptor>`.
    edge_id: Optional[str] = None
    # Section the diagnostic belongs to (`scenario` | `simulation` | `world`
    # | `pipeline` | `money` | `fx` | `calendars` | `regions` | `control_defaults`).
    # Derived from `path` when not set explicitly. Optional — UI uses it for
    # the section navigator filter.
    section: Optional[str] = None
    # Which graph view this diagnostic targets (`topology` | `pipeline`).
    # When set, clicking the diagnostic flips the UI to that view before
    # focusing the node/edge. Backfilled from `section` when omitted.
    graph_view: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        # Backfill section from path when caller didn't set it explicitly so
        # the UI section navigator can group/filter consistently.
        if d.get("section") is None:
            d["section"] = _section_from_path(d.get("path"))
        if d.get("graph_view") is None:
            d["graph_view"] = _graph_view_for_section(d.get("section"))
        return d


def _graph_view_for_section(section: Optional[str]) -> Optional[str]:
    """Default mapping of diagnostic section -> preferred graph view.

    Pipeline-section diagnostics route to the pipeline drill-down; world/region/
    calendar diagnostics route to the topology view. Anything else has no
    natural graph view and the UI falls back to its 'no target' state.
    """
    if section is None:
        return None
    if section == "pipeline":
        return "pipeline"
    if section in {"world", "regions", "calendars"}:
        return "topology"
    return None


_KNOWN_SECTIONS = {
    "scenario", "simulation", "world", "pipeline",
    "money", "currency_catalog", "fx",
    "calendars", "regions", "control_defaults",
}


def _section_from_path(path: Optional[str]) -> Optional[str]:
    """Map a dotted config path to its top-level section, when discoverable."""
    if not path:
        return None
    head = path.split(".", 1)[0].split("[", 1)[0]
    return head if head in _KNOWN_SECTIONS else None


@dataclass
class ValidationReport:
    valid: bool
    errors: list[Diagnostic] = field(default_factory=list)
    warnings: list[Diagnostic] = field(default_factory=list)
    schema_version: Optional[str] = None
    pipeline_schema_version: Optional[str] = None
    summary: Optional[dict[str, Any]] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "errors": [d.to_dict() for d in self.errors],
            "warnings": [d.to_dict() for d in self.warnings],
            "schema_version": self.schema_version,
            "pipeline_schema_version": self.pipeline_schema_version,
            "summary": self.summary,
        }


def _pydantic_diagnostics(exc: ValidationError) -> list[Diagnostic]:
    """Translate pydantic ValidationError into multiple stable-code diagnostics."""
    diags: list[Diagnostic] = []
    for err in exc.errors():
        msg = str(err.get("msg", ""))
        code = _extract_code(msg)
        loc = err.get("loc", ())
        path = ".".join(str(p) for p in loc) if loc else None
        diags.append(Diagnostic(code=code, message=msg, path=path, severity="error"))
    return diags


def _extract_code(msg: str) -> str:
    """Pull E_XXX/W_XXX stable code from a validator message."""
    for token in msg.split():
        stripped = token.rstrip(":,.")
        if stripped.startswith("E_") or stripped.startswith("W_"):
            return stripped
    return "E_CONFIG_INVALID"


def _build_summary(cfg: PrototypeConfig) -> dict[str, Any]:
    pipeline_profiles: list[str] = []
    if cfg.pipeline is not None:
        pipeline_profiles = [p.pipeline_profile_id for p in cfg.pipeline.pipeline_profiles]
    return {
        "scenario_id": cfg.scenario.id,
        "config_version": cfg.config_version,
        "vendor_count": len(cfg.world.vendor_agents),
        "product_count": sum(len(v.products) for v in cfg.world.vendor_agents),
        "pop_count": len(cfg.world.pops),
        "region_count": len(cfg.regions),
        "calendar_count": len(cfg.calendars),
        "pipeline_profile_count": len(pipeline_profiles),
        "pipeline_profile_ids": pipeline_profiles,
    }


def _warning_to_diag(w: ConfigWarning) -> Diagnostic:
    return Diagnostic(code=w.code, message=w.message, path=None, severity="warning")


# ------------------------------------------------ the party a message names
# The loader's warnings, and the errors of its cross-entity checks, give no
# single location: a warning carries no path, and such an error carries none
# or one that names a list and no row of it (`world.pops[].product_links`).
# They quote the ids they name (`Pop 'pop_x' ...`, `Vendor 'v' product 'p'
# ...`). Spec 74 §Visualization interaction minimums: "Diagnostics must
# support opening the named party and, when a graph target exists, focusing
# that target"; spec 104 §Checks: "Open party opens the party the diagnostic
# names in World". The hint is given here, on the report every reader gets
# (`POST /validate`, `POST /analyze`, an editor session), so the page and the
# viewer never disagree.

#: The mark of a list in a path that names no row of it: `world.pops[]`.
_ANY_ROW = "[]"


def _is_id_char(char: str) -> bool:
    return char.isalnum() or char == "_"


def _quoted_ids(message: str, ids: Any) -> list[str]:
    """The ids of `ids` the message quotes, each read as the exact text
    `'<id>'`.

    The quotes of a message are not paired: an id may hold an apostrophe
    itself, and prose may hold one (`channel's`). The longest id is read
    first and the text it takes is not read again, so a part of a quoted id
    is never read as another id (`'o'brien'` quotes `o'brien`, not `o`). A
    quote that touches a letter, a digit or an underscore on its outer side
    is inside a longer text and quotes nothing."""
    taken: list[tuple[int, int]] = []
    found: list[str] = []
    for party_id in sorted(ids, key=lambda value: (-len(value), value)):
        quoted = f"'{party_id}'"
        start = message.find(quoted)
        while start >= 0:
            end = start + len(quoted)
            inside = ((start > 0 and _is_id_char(message[start - 1]))
                      or (end < len(message) and _is_id_char(message[end])))
            if not inside and all(end <= a or start >= b for a, b in taken):
                taken.append((start, end))
                if party_id not in found:
                    found.append(party_id)
            start = message.find(quoted, start + 1)
    return found


def _party_nodes(parsed: Any) -> dict[str, list[tuple[str, Optional[str]]]]:
    """Every id of a vendor, a product or a Pop of the document, with the
    topology nodes it is the id of: `(node id, the vendor node of a product)`.
    An id two parties carry has two entries."""
    # The node ids are the analyzer's own; it imports this module, so the
    # import waits until both are loaded.
    from engine.world_builder import analyze

    found: dict[str, list[tuple[str, Optional[str]]]] = {}

    def add(party_id: Any, node: str, owner: Optional[str] = None) -> None:
        if isinstance(party_id, str) and party_id:
            found.setdefault(party_id, []).append((node, owner))

    world = parsed.get("world") if isinstance(parsed, dict) else None
    world = world if isinstance(world, dict) else {}
    vendors = world.get("vendor_agents")
    for vendor in vendors if isinstance(vendors, list) else []:
        vendor_id = vendor.get("vendor_id") if isinstance(vendor, dict) else None
        if not (isinstance(vendor_id, str) and vendor_id):
            continue
        vendor_node = analyze._vendor_node_id(vendor_id)
        add(vendor_id, vendor_node)
        products = vendor.get("products")
        for product in products if isinstance(products, list) else []:
            product_id = product.get("product_id") if isinstance(product, dict) else None
            if isinstance(product_id, str) and product_id:
                add(product_id, analyze._product_node_id(vendor_id, product_id), vendor_node)
    pops = world.get("pops")
    for pop in pops if isinstance(pops, list) else []:
        pop_id = pop.get("pop_id") if isinstance(pop, dict) else None
        if isinstance(pop_id, str) and pop_id:
            add(pop_id, analyze._pop_node_id(pop_id))
    return found


def named_party_node(message: Any, parsed: Any) -> Optional[str]:
    """The topology node of the party a message names, or None.

    The quoted texts that are the id of a vendor, a product or a Pop of the
    document are read (`_quoted_ids`); any other quoted text (a container,
    an intent, a value) is not a party and is left out. The message names a
    party when
    those ids are the ids of exactly one party, or of one product and the
    vendor that owns it (the product is the party then). An id two parties
    carry, or the ids of two parties, name none: the target could be the
    other one. No world behavior is read here and no id is known beforehand:
    the rule is the same for every code.
    """
    if not isinstance(message, str):
        return None
    parties = _party_nodes(parsed)
    named: dict[str, Optional[str]] = {}
    for text in _quoted_ids(message, parties):
        nodes = parties[text]
        if len(nodes) != 1:
            return None
        node, owner = nodes[0]
        named[node] = owner
    if len(named) == 2:
        # A product and the vendor that owns it: the product.
        named = {node: owner for node, owner in named.items() if owner in named} or named
    if len(named) != 1:
        return None
    (node,) = named
    return node


def _with_party_hint(diagnostic: Diagnostic, parsed: Any) -> Diagnostic:
    """A diagnostic with no target whose path names no single location (no
    path, or one that names a list and no row of it) gets the node of the
    party its message names (`named_party_node`), in the topology view. Its
    `path` and `section` stay as they are: the message gives no location in
    the document. A path that names one location is the location, and the
    message is not read then."""
    if diagnostic.node_id is not None or (diagnostic.path and _ANY_ROW not in diagnostic.path):
        return diagnostic
    try:
        node = named_party_node(diagnostic.message, parsed)
    except Exception:  # noqa: BLE001 - a hint is a convenience, never a failure
        node = None
    if node is not None:
        diagnostic.node_id = node
        diagnostic.graph_view = "topology"
    return diagnostic


def validate_yaml_string(yaml_text: str) -> ValidationReport:
    """Run canonical validation over an in-memory YAML document.

    Always returns a ValidationReport; never raises. Parse errors are surfaced
    as `E_YAML_PARSE` diagnostics so the UI can render them deterministically.
    """
    # Step 1: parse safely. Surfaced as a single E_YAML_PARSE diagnostic on failure.
    try:
        parsed = yamlio.load(yaml_text)
    except yaml.YAMLError as exc:
        return ValidationReport(
            valid=False,
            errors=[Diagnostic(code="E_YAML_PARSE", message=str(exc), path=None)],
        )

    if parsed is None:
        return ValidationReport(
            valid=False,
            errors=[Diagnostic(
                code="E_YAML_EMPTY",
                message="YAML document is empty",
                path=None,
            )],
        )
    if not isinstance(parsed, dict):
        return ValidationReport(
            valid=False,
            errors=[Diagnostic(
                code="E_YAML_TOPLEVEL_NOT_MAPPING",
                message=f"Top-level YAML must be a mapping; got {type(parsed).__name__}",
                path=None,
            )],
        )

    # Step 2: Pydantic schema validation (collects multiple errors at once).
    try:
        PrototypeConfig.model_validate(parsed)
    except ValidationError as exc:
        return ValidationReport(
            valid=False,
            errors=_pydantic_diagnostics(exc),
            schema_version=parsed.get("config_version"),
        )

    # Step 3: Cross-entity validation via canonical loader (fail-fast — matches
    # runtime semantics; deterministic single error if any).
    try:
        cfg, warns = load_config_from_string(yaml_text)
    except ConfigValidationError as exc:
        return ValidationReport(
            valid=False,
            errors=[_with_party_hint(Diagnostic(
                code=exc.code,
                message=exc.message,
                path=exc.field,
                severity="error",
            ), parsed)],
            schema_version=parsed.get("config_version"),
        )

    pipeline_schema = (
        cfg.pipeline.pipeline_schema_version if cfg.pipeline is not None else None
    )
    return ValidationReport(
        valid=True,
        errors=[],
        warnings=[_with_party_hint(_warning_to_diag(w), parsed) for w in warns],
        schema_version=cfg.config_version,
        pipeline_schema_version=pipeline_schema,
        summary=_build_summary(cfg),
    )
