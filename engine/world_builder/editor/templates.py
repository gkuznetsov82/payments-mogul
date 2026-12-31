"""Named templates a session can be opened from (spec 97 §Session API):
`blank_v3`, `prototype_v3_runtime_example`, `v3_pipeline_full`.

The two shipped worlds are read from the checkout when a session opens; they
are templates the author may open, never a source of ids for a kit.
"""

from __future__ import annotations

from pathlib import Path

from engine.world_builder.editor.errors import EditorError

_REPO_ROOT = Path(__file__).resolve().parents[3]

# A blank `v3_runtime` skeleton: the sections every world needs, an empty
# pipeline and an empty world. It does not load until the author adds a vendor
# and a Pop (E_WORLD_MISSING_VENDOR / E_WORLD_MISSING_POP); that is the point
# of a draft. The values are ordinary authored defaults the author may change
# with set_scenario / set_simulation / set_money.
BLANK_V3 = """\
config_version: v0
scenario:
  id: prototype_vendor_pop_v1
  seed: 1
  market_id: market_local_v0
  start_date: '2026-01-01'
simulation:
  tick_wall_clock_base_ms: 10000
  debug_history_max_ticks: 30
  debug_history_default_ticks: 7
  intake_window_ms: 9500
  agent_method_order:
  - Onboard
  - Transact
  agent_iteration_policy: stable_sorted_ids
  count_rounding_mode: half_up
  amount_scale_dp: 2
  amount_rounding_mode: half_up
money:
  amount_rounding_mode: half_up
  default_currency: USD
  enforce_money_object: true
pipeline:
  pipeline_schema_version: v3_runtime
  pipeline_profiles: []
world:
  vendor_agents: []
  pops: []
control_defaults:
  accepting_onboard: true
  accepting_transact: true
"""

_FILE_TEMPLATES = {
    "prototype_v3_runtime_example": _REPO_ROOT / "configs" / "prototype_v3_runtime_example.yaml",
    "v3_pipeline_full": _REPO_ROOT / "tests" / "fixtures" / "v3_pipeline_full.yaml",
}

TEMPLATE_NAMES = ("blank_v3",) + tuple(_FILE_TEMPLATES)


def template_yaml(name: str) -> str:
    if name == "blank_v3":
        return BLANK_V3
    path = _FILE_TEMPLATES.get(name)
    if path is None:
        raise EditorError(
            400, "unknown_template",
            f"'{name}' is not a template; the templates are {list(TEMPLATE_NAMES)}",
            templates=list(TEMPLATE_NAMES))
    if not path.exists():
        raise EditorError(
            404, "template_unavailable",
            f"template '{name}' is read from {path}, which is not in this installation")
    return path.read_text(encoding="utf-8")
