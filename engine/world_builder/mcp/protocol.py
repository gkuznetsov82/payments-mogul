"""JSON-RPC 2.0 and MCP constants of the World Builder MCP server (spec 101
§Required protocol)."""

from __future__ import annotations

from typing import Any, Optional

JSONRPC_VERSION = "2.0"

#: Protocol revisions this server answers `initialize` with, oldest to newest.
#: These are the revisions that open with the `initialize` handshake, which is
#: what spec 101 requires. A host that asks for one of them gets it back; a
#: host that asks for anything else is offered the newest.
PROTOCOL_VERSIONS: tuple[str, ...] = (
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
    "2025-11-25",
)
LATEST_PROTOCOL_VERSION = PROTOCOL_VERSIONS[-1]

# JSON-RPC 2.0 error codes.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
# MCP: a `resources/read` for a URI this server does not serve.
RESOURCE_NOT_FOUND = -32002


class RpcError(Exception):
    """A request this server answers with a JSON-RPC error object."""

    def __init__(self, code: int, message: str, data: Optional[Any] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def to_error(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data is not None:
            error["data"] = self.data
        return error


def negotiate_version(requested: Any) -> str:
    """The revision this server speaks with a host that asked for `requested`."""
    if isinstance(requested, str) and requested in PROTOCOL_VERSIONS:
        return requested
    return LATEST_PROTOCOL_VERSION
