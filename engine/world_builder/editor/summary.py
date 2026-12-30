"""Read tools over a session: world summary, one entity in full, and the
explanation of a diagnostic code (spec 97 §Design assistant, spec 101 §Tools).

The summary is what the assistant and an MCP host read instead of the whole
YAML: ids, classes, links, profiles, fees, demands, opening amounts and
diagnostics.

CONTRACT (the REST routes, the MCP server and the assistant call these):

    world_summary(session) -> dict
    get_entity(session, kind, entity_id, profile_id=None) -> dict
    explain_diagnostic(session, code) -> dict
    ENTITY_KINDS: tuple[str, ...]

`session` is an `EditorSession`; `session.doc` may be None when the text does
not parse. A lookup that finds nothing raises `EditorError(404, ...)`.
"""

from __future__ import annotations

from typing import Any, Optional

from engine.world_builder.editor.errors import EditorError

ENTITY_KINDS: tuple[str, ...] = ()


def world_summary(session: Any) -> dict[str, Any]:
    raise EditorError(501, "not_implemented", "world_summary is not implemented yet")


def get_entity(session: Any, kind: str, entity_id: str,
               profile_id: Optional[str] = None) -> dict[str, Any]:
    raise EditorError(501, "not_implemented", "get_entity is not implemented yet")


def explain_diagnostic(session: Any, code: str) -> dict[str, Any]:
    raise EditorError(501, "not_implemented", "explain_diagnostic is not implemented yet")
