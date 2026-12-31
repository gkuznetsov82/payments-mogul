"""JSON-RPC 2.0 and MCP constants of the World Builder MCP server (spec 101
§Required protocol)."""

from __future__ import annotations

import json
import math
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


# ------------------------------------------------------------ JSON on the wire
#
# Stdout carries only JSON-RPC messages (spec 101 acceptance criterion 5),
# whatever a draft or an argument holds. Python's `json` would write the bare
# tokens NaN and Infinity for a non-finite float, which is not JSON, and UTF-8
# cannot encode an unpaired surrogate. Everything this server writes goes
# through `dumps` and `encode_line`.


def _non_finite(value: float) -> str:
    if math.isnan(value):
        return "NaN"
    return "Infinity" if value > 0 else "-Infinity"


def _safe_int(value: int) -> Any:
    """An integer as JSON carries it. One too long to be written as digits
    (Python refuses the conversion) becomes the text the editor shows for it."""
    if value.bit_length() <= 2000:
        return value
    try:
        str(value)
    except ValueError:
        from ..editor.inspect import int_text
        return int_text(value)
    return value


def _safe_key(key: Any) -> Any:
    if key is None or isinstance(key, (str, bool)):
        return key
    if isinstance(key, int):
        return _safe_int(key)
    if isinstance(key, float):
        return key if math.isfinite(key) else _non_finite(key)
    return json_safe(key) if isinstance(key, (bytes, bytearray, memoryview)) else str(key)


def json_safe(value: Any) -> Any:
    """`value` as data strict JSON can carry. A non-finite float (a YAML
    `.nan` / `.inf`, a JSON number that overflowed) becomes the string `NaN`,
    `Infinity` or `-Infinity`; bytes become text; anything else JSON has no
    form for (a date of a parsed YAML) becomes its `str`."""
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        return _safe_int(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else _non_finite(value)
    if isinstance(value, dict):
        return {_safe_key(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((json_safe(v) for v in value), key=repr)  # members are safe by now
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", "backslashreplace")
    return str(value)


def dumps(value: Any, *, compact: bool = False) -> str:
    """Strict JSON text of `value`: no NaN / Infinity token, and no line
    break (`json` escapes every one inside a string)."""
    return json.dumps(json_safe(value), allow_nan=False, ensure_ascii=False,
                      separators=(",", ":") if compact else None)


def refuse_constant(token: str) -> Any:
    """`parse_constant` of `json.loads`: NaN, Infinity and -Infinity are not JSON."""
    raise ValueError(f"{token} is not JSON")


def well_formed(text: str) -> bool:
    """False when `text` holds an unpaired UTF-16 surrogate (a JSON escape
    such as `\\ud83d` alone: a character cut in half). Such text cannot be
    written as UTF-8, so not to a draft file either."""
    if text.isascii():
        return True
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def all_well_formed(value: Any) -> bool:
    """`well_formed` for every string of parsed JSON, keys included. It does
    not recurse: the parser accepts deeper nesting than the interpreter's
    recursion limit."""
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            if not well_formed(item):
                return False
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return True


def encode_line(text: str) -> bytes:
    """One message as the bytes of a stdout line. An unpaired surrogate (one a
    YAML escape put into a draft) is written as its JSON escape `\\udXXX`: a
    message only holds such a character inside a JSON string, so the line
    stays JSON and the response is never dropped."""
    return text.encode("utf-8", "backslashreplace") + b"\n"
