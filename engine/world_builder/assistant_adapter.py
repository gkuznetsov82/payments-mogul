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

What a call leaves behind: nothing that holds the key. The `Authorization`
header is built for one request; when the call ends the request and the
response are released (the reference cycle httpx makes between a response and
its stream is broken), and a failure is returned as a value so no HTTP
exception, which holds its request, travels with the refusal. Everything the
endpoint sent back is scrubbed of the key before it leaves the call: the
reply text, tool-call ids, names and arguments, and error text. No response
header is relayed. `close()` also stops the calls in flight.

A key shorter than `MIN_SCRUB_KEY_LENGTH` characters is not looked for in
what comes back. A local endpoint that needs no key is given a placeholder
such as `1` or `local`, and replacing every `1` of a tool call's arguments
would break the call. Such a key is held, sent and dropped like any other;
only the replacement is left out, and `key_scrubbed` says so.

What Python cannot promise: the key arrives as an immutable `str`, and the
bytes of a freed `str` or `bytes` object are not wiped. After `close()` no
live object holds the key, but its bytes may remain in freed memory until the
allocator reuses it.
"""

from __future__ import annotations

import asyncio
import gc
import json
from typing import Any, Callable, Optional

import httpx

from engine.world_builder.editor.errors import EditorError

PROVIDER_KIND = "openai_compatible"

#: Seconds one chat-completions request may take.
REQUEST_TIMEOUT_S = 60.0
#: Characters of upstream error text relayed to the user (after scrubbing).
MAX_UPSTREAM_DETAIL = 600

REDACTED = "[redacted]"

#: The shortest key that is replaced in what the endpoint sends back. A
#: shorter key is a placeholder for an endpoint that needs none.
MIN_SCRUB_KEY_LENGTH = 8

#: The transport of every client the adapter opens. `None` is httpx's own
#: network transport; a test sets a factory that returns `httpx.MockTransport`.
transport_factory: Optional[Callable[[], httpx.AsyncBaseTransport]] = None


def _invalid_base_url(message: str) -> EditorError:
    return EditorError(400, "invalid_request", message, field="base_url")


def normalize_base_url(base_url: str) -> str:
    """The base URL without a trailing slash. Refuses a URL that is not plain
    `http(s)://host[:port][/path]`: user info, a query string or a fragment
    could carry a credential, and the base URL is shown in the status.

    The URL of the request is parsed here with httpx's own parser, so a URL
    that passes is one httpx will send to. No refusal repeats the submitted
    text: it may hold a credential."""
    text = base_url.strip()
    if any(ch.isspace() or not ch.isprintable() for ch in text):
        raise _invalid_base_url("base_url must not contain whitespace or control characters")
    if "?" in text or "#" in text:
        raise _invalid_base_url(
            "base_url must not carry user info, a query string or a fragment; "
            "the key goes in api_key")
    text = text.rstrip("/")
    try:
        url: Optional[httpx.URL] = httpx.URL(text + "/chat/completions")
    except (httpx.InvalidURL, ValueError, TypeError):
        url = None
    if url is None or url.scheme not in ("http", "https") or not url.host:
        raise _invalid_base_url(
            "base_url must be an http or https URL, for example https://host/v1")
    authority = text.partition("://")[2].partition("/")[0]
    if url.userinfo or "@" in authority:
        raise _invalid_base_url(
            "base_url must not carry user info, a query string or a fragment; "
            "the key goes in api_key")
    if url.port is not None and not 1 <= url.port <= 65535:
        raise _invalid_base_url("the port of base_url must be between 1 and 65535")
    return text


def _checked_key(api_key: str) -> str:
    """The key, refused when it is not printable ASCII without spaces. It
    becomes an HTTP header value, so it is refused here and not by the HTTP
    client later, with the value in its error; and the scrubber looks for the
    key as it is written."""
    if not api_key or not api_key.isascii() or not api_key.isprintable() or " " in api_key:
        raise EditorError(400, "invalid_request",
                          "api_key must be printable ASCII without spaces", field="api_key")
    return api_key


def _is_scrubbed(secret: str) -> bool:
    """Whether a key is long enough to be replaced in what comes back."""
    return len(secret) >= MIN_SCRUB_KEY_LENGTH


def _key_forms(secret: str) -> tuple[str, ...]:
    """The ways the key may be written in text that comes back: as it is, and
    as a JSON string writes it (a `"` or a `\\` in the key is escaped). None
    for a placeholder key: nothing is replaced then."""
    if not _is_scrubbed(secret):
        return ()
    escaped = json.dumps(secret, ensure_ascii=False)[1:-1]
    return (secret,) if escaped == secret else (secret, escaped)


def _scrub(text: Any, forms: tuple[str, ...]) -> str:
    """`text` with every occurrence of the key replaced."""
    out = text if isinstance(text, str) else str(text)
    for form in forms:
        out = out.replace(form, REDACTED)
    return out


def _scrub_json_text(text: str, forms: tuple[str, ...]) -> str:
    """Scrub a text that may be JSON (tool-call arguments, an error body).
    JSON may write a character as an escape (`\\u0026`, `\\/`), so the text is
    also read as JSON and written plainly: when the key shows only there, the
    plain writing is returned, scrubbed. What `json.loads` reads of the result
    never holds the key."""
    if not forms:
        return text  # a placeholder key: the text is relayed as it came
    text = _scrub(text, forms)
    try:
        plain = json.dumps(json.loads(text), ensure_ascii=False)
    except (ValueError, RecursionError):
        return text  # not JSON
    scrubbed = _scrub(plain, forms)
    return text if scrubbed == plain else scrubbed


def _not_connected() -> EditorError:
    return EditorError(409, "assistant_not_connected", "the assistant is not connected")


def _upstream_error(message: str, forms: tuple[str, ...], *,
                    upstream_status: Optional[int] = None, detail: str = "") -> EditorError:
    return EditorError(
        502, "assistant_upstream_error", _scrub(message, forms),
        upstream_status=upstream_status,
        upstream_detail=_scrub_json_text(detail, forms)[:MAX_UPSTREAM_DETAIL])


class OpenAICompatibleAdapter:
    """One configured endpoint. Holds the key until `close()`."""

    provider_kind = PROVIDER_KIND

    def __init__(self, *, base_url: str, api_key: str, model: str) -> None:
        key = _checked_key(api_key)
        self.base_url = normalize_base_url(base_url)
        self.model = model
        # A bytearray, so `close()` can overwrite the bytes it holds.
        self._key: Optional[bytearray] = bytearray(key.encode("ascii"))
        # Kept as a yes or no, so the status can say it without the key.
        self._scrubbed = _is_scrubbed(key)
        # The exchanges in flight. Each holds a copy of the key for its request.
        self._calls: set[asyncio.Future[Any]] = set()

    # The key must not travel with a copy or a pickle of the session.
    def __reduce__(self) -> Any:
        raise TypeError("an assistant adapter holds a session key and cannot be copied or pickled")

    def __repr__(self) -> str:
        return (f"OpenAICompatibleAdapter(base_url={self.base_url!r}, model={self.model!r}, "
                f"key={'held' if self._key is not None else 'dropped'})")

    @property
    def has_key(self) -> bool:
        return self._key is not None

    @property
    def key_scrubbed(self) -> bool:
        """True while a key is held that is replaced in what the endpoint
        sends back; false for a placeholder key and once the key is dropped."""
        return self._key is not None and self._scrubbed

    def close(self) -> None:
        """Overwrite and drop the key, stop the calls in flight, and collect
        what is left of earlier calls, so no live object holds the key."""
        key = self._key
        self._key = None
        if key is not None:
            for i in range(len(key)):
                key[i] = 0
            del key[:]
        calls, self._calls = self._calls, set()
        for call in calls:
            try:
                # Thread-safe: `close()` may be called from outside the loop.
                call.get_loop().call_soon_threadsafe(call.cancel)
            except RuntimeError:
                pass  # that loop is closed, so the call is over
        calls.clear()
        gc.collect()

    async def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                   *, tool_choice: str = "auto") -> dict[str, Any]:
        """One chat-completions call. Returns the assistant message of the
        first choice: `{"content": str, "tool_calls": [{id, name, arguments}]}`
        with `arguments` the JSON string the model wrote. Every string of the
        answer, and of a refusal, is scrubbed of the key, unless the key is a
        placeholder (`key_scrubbed` is false)."""
        if self._key is None:
            raise _not_connected()
        body = {"model": self.model, "messages": messages, "tools": tools,
                "tool_choice": tool_choice}
        # A task of its own, so `close()` can stop it while it waits.
        call = asyncio.ensure_future(self._exchange(body))
        self._calls.add(call)
        try:
            await asyncio.wait({call})
        finally:
            self._calls.discard(call)
            # Nothing for a finished call. When the caller itself was
            # cancelled, this stops the request it no longer waits for.
            call.cancel()
        outcome = _not_connected() if call.cancelled() else call.result()
        del call
        if isinstance(outcome, EditorError):
            # Raised here, outside any handler: the refusal has no HTTP
            # exception, and so no request, behind it.
            raise outcome
        return outcome

    async def _exchange(self, body: dict[str, Any]) -> Any:
        """The HTTP exchange of one call. Returns the answer, or the refusal
        as a value. The key is read at the start and held for the length of
        the exchange only, so what comes back is scrubbed even when `close()`
        dropped the adapter's key in the meantime."""
        key = self._key
        if key is None:
            return _not_connected()
        secret: Optional[str] = key.decode("ascii")
        forms: Optional[tuple[str, ...]] = _key_forms(secret)
        del key
        response: Optional[httpx.Response] = None
        outcome: Any
        try:
            transport = transport_factory() if transport_factory is not None else None
            async with httpx.AsyncClient(transport=transport, timeout=REQUEST_TIMEOUT_S,
                                         follow_redirects=False) as client:
                # The header is built for this request; the client has no
                # default header that holds the key.
                response = await client.post(
                    f"{self.base_url}/chat/completions", json=body,
                    headers={"Authorization": "Bearer " + secret})
            outcome = _answer_of(response, forms)
        except asyncio.CancelledError:
            # `close()` stopped the call, or the caller went away. Returned,
            # not re-raised: a cancellation kept on the task would keep the
            # frames of the HTTP client, and the request header in them.
            outcome = _not_connected()
        except httpx.TimeoutException:
            outcome = _upstream_error(
                f"the model endpoint did not answer within {REQUEST_TIMEOUT_S:g} seconds", forms)
        except httpx.HTTPError as exc:
            outcome = _upstream_error(
                "the model endpoint could not be reached", forms,
                detail=f"{type(exc).__name__}: {exc}")
        except Exception as exc:
            # Not an `httpx.HTTPError`: `httpx.InvalidURL`, a body that cannot
            # be encoded, a transport that fails in its own way. The route
            # answers a refusal, not a traceback.
            outcome = _upstream_error(
                "the request to the model endpoint could not be made", forms,
                detail=f"{type(exc).__name__}: {exc}")
        finally:
            # Nothing that holds the key outlives the call. httpx binds a
            # response and its stream in a reference cycle, which would keep
            # the response, its body and its request (with the header) alive
            # until the next collection: the cycle is broken here, and the
            # frame lets go of the response and the key.
            if response is not None:
                response.stream = httpx.ByteStream(b"")
            response = secret = forms = None
        return outcome


def _answer_of(response: httpx.Response, forms: tuple[str, ...]) -> Any:
    """The scrubbed assistant message of a response, or the refusal."""
    status = response.status_code
    if status >= 300:
        return _upstream_error(f"the model endpoint answered HTTP {status}", forms,
                               upstream_status=status, detail=response.text)
    try:
        message = response.json()["choices"][0]["message"]
        if not isinstance(message, dict):
            raise TypeError("message is not an object")
        return {"content": _scrub(_text_of(message.get("content")), forms),
                "tool_calls": _tool_calls_of(message.get("tool_calls"), forms)}
    except (ValueError, KeyError, IndexError, TypeError, RecursionError):
        return _upstream_error("the model endpoint did not return a chat completion", forms,
                               upstream_status=status, detail=response.text)


def _text_of(content: Any) -> str:
    """Message content as text. Some endpoints answer a list of parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [p.get("text") for p in content if isinstance(p, dict) and isinstance(p.get("text"), str)]
        return "".join(parts)
    return ""


def _tool_calls_of(raw: Any, forms: tuple[str, ...]) -> list[dict[str, Any]]:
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
            "id": _scrub(entry.get("id") or f"call_{index}", forms),
            "name": _scrub(function.get("name") or "", forms),
            "arguments": _scrub_json_text(arguments, forms),
        })
    return calls
