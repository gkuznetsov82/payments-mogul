"""Refusals of the World Builder editor (spec 97 §Session API).

Two kinds:

- `OperationError`: one operation of a batch cannot be applied to the
  document. The whole preview fails and the draft is unchanged (the batch is
  atomic). It carries a stable machine `reason` and a human message, and for a
  refused delete the list of remaining references.
- `EditorError`: a session-level refusal (unknown session, stale preview,
  export of a document with hard errors, unconfirmed apply, dirty close).
  It carries an HTTP status so the REST layer and the MCP layer answer the
  same way.

Neither is a validation diagnostic. Validation stays the loader's job; these
say why the editor did not even produce a document to validate.
"""

from __future__ import annotations

from typing import Any, Optional


class OperationError(Exception):
    """An operation could not be applied to the parsed document."""

    def __init__(self, reason: str, message: str, *, details: Optional[dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.details: dict[str, Any] = dict(details or {})
        # Filled by the batch runner: which submitted operation failed.
        self.operation: Optional[str] = None
        self.index: Optional[int] = None
        # Filled when the failing primitive was expanded from a kit.
        self.from_kit: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "reason": self.reason,
            "message": self.message,
            "operation": self.operation,
            "index": self.index,
            "from_kit": self.from_kit,
            "details": self.details,
        }


class EditorError(Exception):
    """A session-level refusal. `status` is the HTTP status the REST layer uses."""

    def __init__(self, status: int, reason: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status = status
        self.reason = reason
        self.message = message
        self.extra = extra

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {"ok": False, "reason": self.reason, "message": self.message}
        body.update(self.extra)
        return body
