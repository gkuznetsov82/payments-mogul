"""OpenAI-compatible chat-completions adapter of the in-app assistant
(spec 97 §Design assistant, ADR-0012 decision 11).

One adapter, no vendor SDK: `POST {base_url}/chat/completions` with
`Authorization: Bearer <key>` and the body `{model, messages, tools,
tool_choice}`. Several providers accept that shape with a user key and a base
URL; a later adapter may add another provider without changing the operation
catalog.

The adapter is the only holder of the user's key. It keeps it in process
memory, never in its `repr`, never in an exception message, and `close()`
overwrites it. The only outbound request it makes is to the base URL the user
configured: redirects are not followed, so the key is never sent to a host
the user did not name.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

import httpx

from engine.world_builder.editor.errors import EditorError

PROVIDER_KIND = "openai_compatible"

#: Seconds one chat-completions request may take.
REQUEST_TIMEOUT_S = 60.0
#: Characters of upstream error text relayed to the user (after scrubbing).
MAX_UPSTREAM_DETAIL = 600

REDACTED = "[redacted]"

#: The transport of every client the adapter opens. `None` is httpx's own
#: network transport; a test sets a factory that returns `httpx.MockTransport`.
transport_factory: Optional[Callable[[], httpx.AsyncBaseTransport]] = None


def normalize_base_url(base_url: str) -> str:
    """The base URL without a trailing slash. Refuses a URL that is not plain
    `http(s)://host[:port][/path]`: user info, a query string or a fragment
    could carry a credential, and the base URL is shown in the status."""
    text = base_url.strip()
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise EditorError(
            400, "invalid_request",
            "base_url must be an http or https URL, for example https://host/v1",
            field="base_url")
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        raise EditorError(
            400, "invalid_request",
            "base_url must not carry user info, a query string or a fragment; "
            "the key goes in api_key",
            field="base_url")
    return text.rstrip("/")


class OpenAICompatibleAdapter:
    """One configured endpoint. Holds the key until `close()`."""

    provider_kind = PROVIDER_KIND

    def __init__(self, *, base_url: str, api_key: str, model: str) -> None:
        self.base_url = normalize_base_url(base_url)
        self.model = model
        # A bytearray, so `close()` can overwrite the bytes it holds.
        self._key: Optional[bytearray] = bytearray(api_key.encode("utf-8"))

    # The key must not travel with a copy or a pickle of the session.
    def __reduce__(self) -> Any:
        raise TypeError("an assistant adapter holds a session key and cannot be copied or pickled")

    def __repr__(self) -> str:
        return (f"OpenAICompatibleAdapter(base_url={self.base_url!r}, model={self.model!r}, "
                f"key={'held' if self._key is not None else 'dropped'})")

    @property
    def has_key(self) -> bool:
        return self._key is not None

    def close(self) -> None:
        """Overwrite and drop the key."""
        key = self._key
        self._key = None
        if key is not None:
            for i in range(len(key)):
                key[i] = 0
            del key[:]

    def scrub(self, text: Any) -> str:
        """`text` with every occurrence of the key replaced."""
        out = text if isinstance(text, str) else str(text)
        if self._key:
            out = out.replace(self._key.decode("utf-8"), REDACTED)
        return out

    def _upstream_error(self, message: str, *, upstream_status: Optional[int] = None,
                        detail: str = "") -> EditorError:
        detail = self.scrub(detail)[:MAX_UPSTREAM_DETAIL]
        return EditorError(
            502, "assistant_upstream_error", self.scrub(message),
            upstream_status=upstream_status, upstream_detail=detail)

    async def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                   *, tool_choice: str = "auto") -> dict[str, Any]:
        """One chat-completions call. Returns the assistant message of the
        first choice: `{"content": str, "tool_calls": [{id, name, arguments}]}`
        with `arguments` the raw JSON string the model wrote."""
        if self._key is None:
            raise EditorError(409, "assistant_not_connected", "the assistant is not connected")
        body = {"model": self.model, "messages": messages, "tools": tools,
                "tool_choice": tool_choice}
        transport = transport_factory() if transport_factory is not None else None
        try:
            async with httpx.AsyncClient(transport=transport, timeout=REQUEST_TIMEOUT_S,
                                         follow_redirects=False) as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    json=body,
                    headers={"Authorization": "Bearer " + self._key.decode("utf-8")},
                )
        except httpx.TimeoutException:
            # `from None`: the httpx exception holds the request and its headers.
            raise self._upstream_error(
                f"the model endpoint did not answer within {REQUEST_TIMEOUT_S:g} seconds") from None
        except httpx.HTTPError as exc:
            raise self._upstream_error(
                "the model endpoint could not be reached",
                detail=f"{type(exc).__name__}: {exc}") from None
        if response.status_code >= 300:
            raise self._upstream_error(
                f"the model endpoint answered HTTP {response.status_code}",
                upstream_status=response.status_code, detail=response.text)
        try:
            payload = response.json()
            message = payload["choices"][0]["message"]
            if not isinstance(message, dict):
                raise TypeError("message is not an object")
        except (ValueError, KeyError, IndexError, TypeError):
            raise self._upstream_error(
                "the model endpoint did not return a chat completion",
                upstream_status=response.status_code, detail=response.text) from None
        return {"content": _text_of(message.get("content")),
                "tool_calls": _tool_calls_of(message.get("tool_calls"))}


def _text_of(content: Any) -> str:
    """Message content as text. Some endpoints answer a list of parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [p.get("text") for p in content if isinstance(p, dict) and isinstance(p.get("text"), str)]
        return "".join(parts)
    return ""


def _tool_calls_of(raw: Any) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return calls
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            continue
        function = entry.get("function") if isinstance(entry.get("function"), dict) else {}
        arguments = function.get("arguments")
        if not isinstance(arguments, str):
            # An endpoint that answers an object where the contract has a string.
            arguments = json.dumps(arguments if arguments is not None else {})
        calls.append({
            "id": str(entry.get("id") or f"call_{index}"),
            "name": str(function.get("name") or ""),
            "arguments": arguments,
        })
    return calls
