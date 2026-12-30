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

Stable reasons of a refused delete (spec 97 §Delete):

- `references_remain`: references remain and the chosen path does not settle
  them. `details` carries `target`, `references`, `choices` (`cancel` and the
  paths that can be used), `unavailable` (path -> why it cannot be used) and
  `also_deletes` (the entities `cascade` deletes beyond the target).
- `would_leave_vendor_without_product`: `delete_product` of a vendor's last
  product on a path other than `cascade`, when the batch leaves the vendor
  with no product. Same `details`. A rebind asked there is refused with this
  reason whatever its map. It is raised after the batch, for the delete that
  left the vendor empty: an earlier delete of a last product that the batch
  followed with another product is not the one refused. When a later
  operation of the batch renamed the vendor, `details.target` names it by the
  id it has at the end of the batch, `details.target_when_run` keeps the key
  the delete ran with, and the message gives both ids. `details.references`
  are those the delete listed when it ran.
- `rebind_target_invalid`: a rebind target is missing or cannot be named by
  the reference.
- `rebind_not_offered`: `rebind` asked of a delete that does not offer it
  (`delete_pop`).

`choices` and `unavailable` are true for the batch the refusal was raised in.
When the batch holds other operations, the batch runner tries each path in
place of the refused operation (`PathTrial`) and the refusal is restated on
what the trials show.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional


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
        # Set by an operation whose refusal asks the author to choose a path
        # (`details.choices`, `details.unavailable`). The batch runner calls
        # it, after it has put the paths it tried into `details`, with those
        # trials by path. The operation restates the rest of the refusal. It
        # returns another refusal to raise in place of this one, or None.
        self.in_batch: Optional[Callable[[dict[str, "PathTrial"]], Optional["OperationError"]]] = None

    def retell(self, message: str) -> None:
        """Replace the human message."""
        self.message = message
        self.args = (message,)

    def to_dict(self) -> dict[str, Any]:
        return {
            "reason": self.reason,
            "message": self.message,
            "operation": self.operation,
            "index": self.index,
            "from_kit": self.from_kit,
            "details": self.details,
        }


@dataclass
class PathTrial:
    """How a batch went with one path tried in place of a refused operation."""

    path: str
    #: The refusal the trial ended with; None when the batch stands.
    error: Optional[OperationError]
    #: The operation itself refused the path (its handler, or a check it
    #: deferred to the end of the batch).
    refused_here: bool = False

    @property
    def usable(self) -> bool:
        return self.error is None

    @property
    def reason(self) -> str:
        """Why the path cannot be used, as a sentence."""
        if self.error is None:
            return ""
        if self.refused_here:
            return self.error.message
        at = "" if self.error.index is None else f" at operation {self.error.index + 1}"
        named = f" ({self.error.operation})" if self.error.operation else ""
        return f"with this path the batch is refused{at}{named}: {self.error.message}"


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
