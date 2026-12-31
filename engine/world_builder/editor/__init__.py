"""World Builder editor (spec 97, ADR-0012): sessions, named operations,
kits, guided delete, saved drafts.

- `session.store`   the process-wide `SessionStore`
- `registry`        the operation catalog and the batch runner
- `operations/`     the operation families (one module per group)
- `summary`         world summary, entity lookup, diagnostic explanations
- `inspect`         labeled fields for the details pane
- `api`             the REST routes of spec 97 §Session API
"""

from engine.world_builder.editor.errors import EditorError, OperationError
from engine.world_builder.editor.session import EditorSession, SessionStore, store

__all__ = ["EditorError", "OperationError", "EditorSession", "SessionStore", "store"]
