"""In-app design assistant (spec 97 §Design assistant, acceptance criteria 11
and 12; ADR-0012 decisions 11, 12 and 17).

The model endpoint is a fake: an `httpx.MockTransport` that records every
request and answers from a script (first a `tool_calls` message, then a final
message), and for the log test a real HTTP server on the loopback interface,
so httpx's own logging path runs. No request leaves the machine.

Covers:
- criterion 11: with a configured key the assistant proposes `set_fee_price`
  on an existing fee of the shipped default world; the proposal is a pending
  preview with origin `assistant`; the draft changes only on the user's
  `POST /session/{id}/apply`
- the key is in no response body, no export, no saved draft, no `repr`, no
  log record and no stdout / stderr
- the adapter sends the key as `Authorization: Bearer`, and sends the rules,
  the brief, the summary, the diagnostics and the catalog, not the YAML
- criterion 12: disconnect, and closing the session, drop the key
- refusals: unsupported provider kind, malformed requests, upstream errors
  with the key scrubbed, a model that answers YAML instead of a tool call
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import pickle
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx
import pytest
from fastapi.testclient import TestClient

from engine.world_builder import assistant as assistant_mod
from engine.world_builder import assistant_adapter
from engine.world_builder.editor import document as d
from engine.world_builder.editor import registry
from engine.world_builder.editor import summary as summary_mod
from engine.world_builder.editor.errors import EditorError
from engine.world_builder.editor.session import store
from engine.world_builder.service import app
from engine.world_builder.validation import validate_yaml_string

FAKE_KEY = "sk-test-DO-NOT-LEAK-7f3a"
BASE_URL = "https://models.example.test/v1"
MODEL = "fake-model-1"
DEFAULT_WORLD = "prototype_v3_runtime_example"


# ------------------------------------------------------------------ fixtures


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture(autouse=True)
def drafts_in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Nothing is written outside pytest's tmp_path."""
    target = tmp_path / "drafts"
    monkeypatch.setenv("PAYMENTS_MOGUL_WB_DRAFTS_DIR", str(target))
    return target


@pytest.fixture(autouse=True)
def close_sessions() -> Iterator[None]:
    yield
    for session in store.sessions():
        store.close(session.session_id, on_dirty="discard")


class FakeEndpoint:
    """An OpenAI-compatible chat-completions endpoint. Answers the scripted
    steps in order and repeats the last one. A step is a response, or a
    function of the request that returns one."""

    def __init__(self, *steps: Any) -> None:
        self.steps = list(steps)
        self.requests: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append({
            "method": request.method,
            "url": str(request.url),
            "headers": dict(request.headers),
            "text": request.content.decode("utf-8"),
            "body": json.loads(request.content),
        })
        step = self.steps[min(len(self.requests), len(self.steps)) - 1]
        return step(request) if callable(step) else step


def completion(message: dict[str, Any], status: int = 200) -> httpx.Response:
    return httpx.Response(status, json={
        "id": "chatcmpl-test", "object": "chat.completion", "model": MODEL,
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
    })


def says(text: str) -> httpx.Response:
    return completion({"role": "assistant", "content": text})


def calls(*tool_calls: tuple[str, Any]) -> httpx.Response:
    return completion({"role": "assistant", "content": None, "tool_calls": [
        {"id": f"call_{i}", "type": "function",
         "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}
        for i, (name, args) in enumerate(tool_calls)
    ]})


@pytest.fixture()
def endpoint(monkeypatch: pytest.MonkeyPatch) -> Callable[..., FakeEndpoint]:
    def install(*steps: Any) -> FakeEndpoint:
        fake = FakeEndpoint(*steps)
        monkeypatch.setattr(assistant_adapter, "transport_factory", lambda: httpx.MockTransport(fake))
        return fake
    return install


def open_session(client: TestClient, template: str = DEFAULT_WORLD) -> str:
    response = client.post("/session/open", json={"template": template})
    assert response.status_code == 200, response.text
    return response.json()["session_id"]


def connect(client: TestClient, session_id: str, **overrides: Any) -> Any:
    body = {"provider_kind": "openai_compatible", "base_url": BASE_URL,
            "api_key": FAKE_KEY, "model": MODEL, **overrides}
    return client.post(f"/session/{session_id}/assistant/connect", json=body)


def send(client: TestClient, session_id: str, text: str) -> Any:
    return client.post(f"/session/{session_id}/assistant/message", json={"text": text})


def first_fee(doc: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """An existing fee of the open document: (pipeline_profile_id, fee row)."""
    for profile in d.profiles(doc):
        for _, fee in d.iter_fees(profile):
            return profile["pipeline_profile_id"], fee
    raise AssertionError("the document has no fee")


def fee_of(doc: dict[str, Any], profile_id: str, fee_id: str) -> dict[str, Any]:
    found = d.find_fee(d.require_profile(doc, profile_id), fee_id)
    assert found is not None
    return found[1]


def system_text(request: dict[str, Any]) -> str:
    messages = request["body"]["messages"]
    assert messages[0]["role"] == "system"
    return messages[0]["content"]


def tool_results(request: dict[str, Any]) -> list[dict[str, Any]]:
    return [json.loads(m["content"]) for m in request["body"]["messages"] if m["role"] == "tool"]


# ------------------------------------------------- criterion 11: the proposal


def _propose_and_confirm(client: TestClient, endpoint: Callable[..., FakeEndpoint],
                         operations: list[dict[str, Any]]) -> dict[str, Any]:
    """The flow of criterion 11 for one batch: the model proposes it, the
    proposal is a pending preview, the draft is unchanged until the user
    applies it. Returns what the caller asserts on."""
    session_id = open_session(client)
    before = client.get(f"/session/{session_id}").json()
    fake = endpoint(calls(("preview_operations", {"operations": operations})),
                    says("I previewed the change. It waits for your confirmation in World Builder."))
    assert connect(client, session_id).status_code == 200

    response = send(client, session_id, "Please make this change.")
    assert response.status_code == 200, response.text
    answer = response.json()

    # The proposal is a preview: the response carries its whole body.
    assert answer["ok"] is True and answer["session_id"] == session_id
    assert answer["tool_calls"] == ["preview_operations"]
    assert answer["rounds"] == 2 and len(fake.requests) == 2
    assert answer["reply"].startswith("I previewed the change")
    assert len(answer["proposals"]) == 1
    proposal = answer["proposals"][0]
    assert proposal["operations"] == [op["op"] for op in operations]
    preview = answer["preview"]
    assert preview is not None
    assert preview["preview_id"] == proposal["preview_id"]
    assert preview["origin"] == "assistant"
    assert preview["operations"] == operations
    assert proposal["valid"] == preview["valid"]
    assert proposal["error_codes"] == [e["code"] for e in preview["validation"]["errors"]]
    assert preview["diff"], "the preview names the fields the batch changes"

    # The model was told the same preview, compactly, and that it is not applied.
    told = tool_results(fake.requests[1])
    assert len(told) == 1
    assert told[0]["preview_id"] == proposal["preview_id"]
    assert told[0]["applied"] is False
    assert told[0]["valid"] == preview["valid"]
    assert [row["path"] for row in told[0]["diff"]["listed"]] == [row["path"] for row in preview["diff"]]
    assert "document" not in told[0] and "validation" not in told[0]

    # It is listed as a pending preview of the session, with its origin.
    state = client.get(f"/session/{session_id}").json()
    listed = {p["preview_id"]: p for p in state["pending_previews"]}
    assert listed[proposal["preview_id"]]["origin"] == "assistant"
    assert client.get(f"/session/{session_id}/preview/{proposal['preview_id']}").json() == preview

    # The session document is unchanged until the user applies the preview.
    assert state["document"]["yaml_text"] == before["document"]["yaml_text"]
    assert state["revision"] == before["revision"]
    assert state["undo_depth"] == 0 and state["dirty"] is False

    applied = client.post(f"/session/{session_id}/apply", json={"preview_id": proposal["preview_id"]})
    assert applied.status_code == 200, applied.text
    after = applied.json()
    assert after["revision"] == before["revision"] + 1
    assert after["document"]["yaml_text"] == preview["document"]["yaml_text"]
    assert after["undo_depth"] == 1
    return {"session_id": session_id, "before": before, "after": after, "preview": preview,
            "fake": fake}


def test_criterion_11_assistant_proposes_set_fee_price_as_a_preview(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    assert registry.get_spec("set_fee_price") is not None, "set_fee_price is not registered"
    doc = d.parse_yaml((Path(__file__).parent.parent / "configs" / f"{DEFAULT_WORLD}.yaml").read_text())
    profile_id, fee = first_fee(doc)
    fee_id = fee["fee_id"]
    new_price = 0.0317
    assert fee.get("amount_percentage") != new_price

    flow = _propose_and_confirm(client, endpoint, [{
        "op": "set_fee_price",
        "args": {"pipeline_profile_id": profile_id, "fee_id": fee_id, "amount_percentage": new_price},
    }])

    # Before the apply the fee kept its price; after it, it carries the new one.
    assert fee_of(flow["before"]["document"]["parsed"], profile_id, fee_id).get("amount_percentage") \
        == fee.get("amount_percentage")
    assert fee_of(flow["after"]["document"]["parsed"], profile_id, fee_id)["amount_percentage"] == new_price
    assert any(fee_id in row["path"] for row in flow["preview"]["diff"])
    # The price change keeps the world loadable, and the loader says so, not the assistant.
    assert flow["preview"]["valid"] is True
    assert validate_yaml_string(flow["after"]["document"]["yaml_text"]).valid is True


def test_assistant_proposes_set_scenario_as_a_preview(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    """The same flow with a document operation."""
    flow = _propose_and_confirm(client, endpoint, [{"op": "set_scenario", "args": {"seed": 4242}}])
    assert flow["before"]["document"]["parsed"]["scenario"]["seed"] != 4242
    assert flow["after"]["document"]["parsed"]["scenario"]["seed"] == 4242
    assert flow["preview"]["valid"] is True


# ------------------------------------------------------- the key stays inside


def test_key_is_in_no_response_export_draft_repr_or_log(
        client: TestClient, endpoint: Callable[..., FakeEndpoint], drafts_in_tmp: Path,
        caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(logging.DEBUG)  # the root logger: every logger of the process
    for name in ("httpx", "httpcore", "engine.world_builder.assistant"):
        caplog.set_level(logging.DEBUG, logger=name)
    bodies: list[str] = []

    def record(response: Any) -> Any:
        bodies.append(response.text)
        return response

    session_id = open_session(client)
    endpoint(calls(("preview_operations", {"operations": [{"op": "set_scenario", "args": {"seed": 99}}]})),
             says("Previewed."))
    record(client.get(f"/session/{session_id}/assistant"))
    connected = record(connect(client, session_id))
    assert connected.status_code == 200
    assert connected.json() == {
        "ok": True, "session_id": session_id, "connected": True,
        "provider_kind": "openai_compatible", "base_url": BASE_URL, "model": MODEL,
        "message_count": 0, "supported_provider_kinds": ["openai_compatible"],
    }
    connection = store.get(session_id).assistant
    assert FAKE_KEY not in repr(connection)
    assert FAKE_KEY not in str(connection)
    assert FAKE_KEY not in repr(connection._adapter)
    assert FAKE_KEY not in repr(vars(connection))
    assert FAKE_KEY not in json.dumps(connection.status())

    answer = record(send(client, session_id, "Set the seed to 99."))
    assert answer.status_code == 200
    preview_id = answer.json()["proposals"][0]["preview_id"]
    status = record(client.get(f"/session/{session_id}/assistant")).json()
    assert status["connected"] is True and status["message_count"] == 2
    state = record(client.get(f"/session/{session_id}"))
    assert state.json()["assistant"] == {
        "connected": True, "provider_kind": "openai_compatible", "base_url": BASE_URL,
        "model": MODEL, "message_count": 2,
    }
    record(client.post(f"/session/{session_id}/apply", json={"preview_id": preview_id}))

    # The exported YAML.
    exported = record(client.post(f"/session/{session_id}/export"))
    assert exported.status_code == 200, exported.text
    assert exported.json()["exported"] is True
    assert FAKE_KEY not in exported.json()["normalized_yaml"]

    # A saved draft, with its undo history, as it is on disk.
    saved = record(client.post(f"/session/{session_id}/save", json={"label": "with assistant"}))
    assert saved.status_code == 200, saved.text
    draft_path = Path(saved.json()["path"])
    assert draft_path.parent == drafts_in_tmp
    for path in drafts_in_tmp.iterdir():
        assert FAKE_KEY not in path.read_text(encoding="utf-8")
    assert json.loads(draft_path.read_text(encoding="utf-8"))["undo"], "the draft holds the history"

    record(client.get(f"/session/{session_id}"))
    record(client.post(f"/session/{session_id}/assistant/disconnect"))
    record(client.get(f"/session/{session_id}/assistant"))

    # No response body of the flow, no log record and no console output.
    assert all(FAKE_KEY not in body for body in bodies)
    assert FAKE_KEY not in caplog.text
    for entry in caplog.records:
        assert FAKE_KEY not in entry.getMessage()
        assert FAKE_KEY not in repr(entry.__dict__)
    out, err = capsys.readouterr()
    assert FAKE_KEY not in out and FAKE_KEY not in err
    # The assistant's own log names the model and the counts, nothing else.
    own = [r.getMessage() for r in caplog.records if r.name == "engine.world_builder.assistant"]
    assert any("rounds=2" in line and MODEL in line for line in own)


class _LoopbackHandler(BaseHTTPRequestHandler):
    seen: list[dict[str, Any]] = []

    def do_POST(self) -> None:  # noqa: N802 (http.server's name)
        length = int(self.headers.get("Content-Length") or 0)
        type(self).seen.append({"path": self.path, "authorization": self.headers.get("Authorization"),
                                "body": json.loads(self.rfile.read(length))})
        payload = json.dumps({"choices": [{"index": 0, "finish_reason": "stop", "message": {
            "role": "assistant", "content": "Hello from the loopback endpoint."}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args: Any) -> None:  # the fake endpoint's own access log stays silent
        return


def test_key_is_not_logged_on_the_real_http_path(
        client: TestClient, monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    """The same check over a real socket, so httpx and httpcore log what they
    log in the service (their DEBUG records include request traces)."""
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "127.0.0.1,localhost")
    assert assistant_adapter.transport_factory is None
    _LoopbackHandler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _LoopbackHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        caplog.set_level(logging.DEBUG)
        for name in ("httpx", "httpcore"):
            caplog.set_level(logging.DEBUG, logger=name)
        session_id = open_session(client, "blank_v3")
        # A trailing slash on the base URL is accepted.
        base_url = f"http://127.0.0.1:{server.server_address[1]}/v1/"
        assert connect(client, session_id, base_url=base_url).status_code == 200
        answer = send(client, session_id, "Hello.")
        assert answer.status_code == 200, answer.text
        assert answer.json()["reply"] == "Hello from the loopback endpoint."
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert len(_LoopbackHandler.seen) == 1
    assert _LoopbackHandler.seen[0]["path"] == "/v1/chat/completions"
    assert _LoopbackHandler.seen[0]["authorization"] == f"Bearer {FAKE_KEY}"
    assert any(r.name.startswith(("httpx", "httpcore")) for r in caplog.records), \
        "the HTTP client's own log records were captured"
    assert FAKE_KEY not in caplog.text
    for entry in caplog.records:
        assert FAKE_KEY not in repr(entry.__dict__)
    out, err = capsys.readouterr()
    assert FAKE_KEY not in out and FAKE_KEY not in err


# ------------------------------------------------- what the endpoint is sent


def test_adapter_sends_the_key_and_the_summary_not_the_yaml(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    session_id = open_session(client)
    fake = endpoint(says("What would you like to change?"))
    assert connect(client, session_id, base_url=BASE_URL + "/").status_code == 200
    assert send(client, session_id, "Hello.").status_code == 200

    (request,) = fake.requests
    # The adapter really uses the key, on the configured endpoint only.
    assert request["method"] == "POST"
    assert request["url"] == BASE_URL + "/chat/completions"
    assert request["headers"]["authorization"] == f"Bearer {FAKE_KEY}"
    assert FAKE_KEY not in request["text"]

    body = request["body"]
    assert sorted(body) == ["messages", "model", "tool_choice", "tools"]
    assert body["model"] == MODEL and body["tool_choice"] == "auto"
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert body["messages"][1]["content"] == "Hello."

    system = system_text(request)
    session = store.get(session_id)
    # The rules, the learning-path brief, the summary, the diagnostics, the catalog.
    assert assistant_mod.ASSISTANT_RULES in system
    brief = (Path(__file__).parent.parent / "docs" / "spec" / "102-world-builder-learning-path.md").read_text()
    assert brief in system
    summary = summary_mod.world_summary(session)
    assert assistant_mod._dumps(summary) in system
    assert "diagnostics" in summary, "the summary is what carries the current diagnostics"
    catalog = assistant_mod.compact_catalog()
    assert catalog in system
    for entry in registry.catalog():
        assert f"{entry['name']}(" in catalog
    assert "- set_scenario(seed, market_id, start_date): " in catalog
    # Compact: names and summaries, not the argument schemas.
    assert "additionalProperties" not in system and len(catalog) < len(json.dumps(registry.catalog()))

    # Not the YAML: neither the whole text nor any authored line of a profile.
    yaml_text = session.yaml_text
    assert len(yaml_text) > 5000
    for message in body["messages"]:
        assert yaml_text not in (message["content"] or "")
    assert yaml_text not in request["text"]
    assert json.dumps(yaml_text)[1:-1] not in request["text"]
    yaml_lines = {line for line in yaml_text.splitlines() if len(line.strip()) > 30}
    carried = [line for line in yaml_lines if line in system]
    assert len(carried) < len(yaml_lines) / 10, "the system message is not the YAML in disguise"

    # The tools: read one entity, describe operations, preview. No apply.
    names = [t["function"]["name"] for t in body["tools"]]
    assert names == ["get_entity", "describe_operations", "preview_operations"]
    assert all(t["type"] == "function" for t in body["tools"])
    assert not any("apply" in name for name in names)


def test_current_diagnostics_are_given_to_the_model(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    """A draft with hard errors: the model reads the loader's codes and messages."""
    session_id = open_session(client, "blank_v3")
    session = store.get(session_id)
    errors = session.validation["errors"]
    assert errors and session.valid is False
    fake = endpoint(says("The draft has hard errors."))
    connect(client, session_id)
    assert send(client, session_id, "What is wrong?").status_code == 200
    system = json.loads(system_text(fake.requests[0]).split("(JSON)", 1)[1].split("\n\n", 2)[2])
    assert system["valid"] is False
    assert [(e["code"], e["message"]) for e in system["diagnostics"]["errors"]] \
        == [(e["code"], e["message"]) for e in errors]


def test_summary_is_sent_once_per_request_and_follows_the_draft(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    session_id = open_session(client)
    fake = endpoint(
        calls(("preview_operations", {"operations": [{"op": "set_scenario", "args": {"seed": 777}}]})),
        says("Previewed."), says("Yes."))
    connect(client, session_id)
    first = send(client, session_id, "Set the seed to 777.").json()
    client.post(f"/session/{session_id}/apply", json={"preview_id": first["proposals"][0]["preview_id"]})
    assert send(client, session_id, "Is it applied?").status_code == 200

    last = fake.requests[-1]["body"]["messages"]
    # One system message, first; the conversation follows it without older copies of the state.
    assert [m["role"] for m in last] == ["system", "user", "assistant", "tool", "assistant", "user"]
    assert last[2]["tool_calls"][0]["function"]["name"] == "preview_operations"
    assert last[3]["tool_call_id"] == last[2]["tool_calls"][0]["id"]
    session = store.get(session_id)
    assert session.doc["scenario"]["seed"] == 777
    assert assistant_mod._dumps(summary_mod.world_summary(session)) in last[0]["content"]
    assert client.get(f"/session/{session_id}/assistant").json()["message_count"] == 4


def test_model_reads_one_entity_and_operation_schemas(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    session_id = open_session(client)
    session = store.get(session_id)
    profile_id, fee = first_fee(session.doc)
    kind = next(k for k in summary_mod.ENTITY_KINDS if "fee" in k)
    fake = endpoint(
        calls(("get_entity", {"kind": kind, "id": fee["fee_id"], "profile_id": profile_id}),
              ("describe_operations", {"names": ["set_scenario", "no_such_operation"]}),
              ("get_entity", {"kind": kind, "id": "no_such_fee_anywhere"})),
        says("Read."))
    connect(client, session_id)
    answer = send(client, session_id, "Tell me about that fee.").json()
    assert answer["tool_calls"] == ["get_entity", "describe_operations", "get_entity"]
    assert answer["proposals"] == [] and answer["preview"] is None

    entity, described, missing = tool_results(fake.requests[1])
    assert entity == json.loads(assistant_mod._dumps(
        summary_mod.get_entity(session, kind, fee["fee_id"], profile_id)))
    assert [op["name"] for op in described["operations"]] == ["set_scenario"]
    assert described["operations"][0]["arguments"]["properties"].keys() >= {"seed", "start_date"}
    assert described["unknown"] == ["no_such_operation"]
    # A lookup that finds nothing is an answer to the model, not a failed request.
    assert missing["ok"] is False and missing["reason"]


# -------------------------------------------- criterion 12: dropping the key


def test_criterion_12_disconnect_drops_the_key(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    session_id = open_session(client)
    fake = endpoint(says("Hello."))
    connect(client, session_id)
    assert send(client, session_id, "Hello.").status_code == 200
    session = store.get(session_id)
    connection = session.assistant
    adapter = connection._adapter
    key_bytes = adapter._key
    assert bytes(key_bytes) == FAKE_KEY.encode() and connection.connected

    response = client.post(f"/session/{session_id}/assistant/disconnect")
    assert response.status_code == 200
    assert response.json()["connected"] is False and response.json()["model"] is None

    # Dropped from the process: the session holds no connection, and the old
    # connection and adapter hold neither the key nor the conversation.
    assert session.assistant is None
    assert connection.connected is False and connection._adapter is None
    assert adapter._key is None and adapter.has_key is False
    assert bytes(key_bytes) == b"", "the bytes the adapter held were overwritten and emptied"
    assert connection._messages == []
    assert FAKE_KEY not in repr(vars(connection)) and FAKE_KEY not in repr(vars(adapter))

    status = client.get(f"/session/{session_id}/assistant").json()
    assert status["connected"] is False and status["message_count"] == 0
    assert client.get(f"/session/{session_id}").json()["assistant"] == {"connected": False}

    # A further message is refused and nothing is sent upstream.
    sent = len(fake.requests)
    refused = send(client, session_id, "Are you there?")
    assert refused.status_code == 409
    assert refused.json()["reason"] == "assistant_not_connected"
    assert len(fake.requests) == sent
    # The dropped adapter cannot be used either.
    with pytest.raises(EditorError) as info:
        asyncio.run(adapter.chat([{"role": "user", "content": "x"}], []))
    assert info.value.reason == "assistant_not_connected"
    # Disconnecting twice is not an error.
    assert client.post(f"/session/{session_id}/assistant/disconnect").status_code == 200


def test_closing_the_session_drops_the_key(client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    session_id = open_session(client)
    endpoint(says("Hello."))
    connect(client, session_id)
    session = store.get(session_id)
    connection, adapter = session.assistant, session.assistant._adapter
    key_bytes = adapter._key

    closed = client.post(f"/session/{session_id}/close", json={})
    assert closed.status_code == 200 and closed.json()["closed"] is True
    assert session.assistant is None
    assert connection.connected is False and adapter._key is None and bytes(key_bytes) == b""
    assert send(client, session_id, "Hello?").status_code == 404
    assert client.get(f"/session/{session_id}/assistant").status_code == 404


def test_reconnect_replaces_the_connection_and_drops_the_old_key(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    session_id = open_session(client, "blank_v3")
    fake = endpoint(says("Hello."))
    connect(client, session_id)
    send(client, session_id, "Hello.")
    old = store.get(session_id).assistant
    old_adapter = old._adapter

    other_key = "sk-test-ANOTHER-KEY-91bc"
    assert connect(client, session_id, api_key=other_key, model="fake-model-2").status_code == 200
    new = store.get(session_id).assistant
    assert new is not old and old.connected is False and old_adapter._key is None
    status = client.get(f"/session/{session_id}/assistant").json()
    assert status["model"] == "fake-model-2" and status["message_count"] == 0
    send(client, session_id, "Hello again.")
    assert fake.requests[-1]["headers"]["authorization"] == f"Bearer {other_key}"
    assert fake.requests[-1]["body"]["model"] == "fake-model-2"
    assert [m["role"] for m in fake.requests[-1]["body"]["messages"]] == ["system", "user"]


def test_disconnect_while_the_model_answers_refuses_the_answer(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    session_id = open_session(client, "blank_v3")
    session = store.get(session_id)

    def disconnect_then_answer(_: httpx.Request) -> httpx.Response:
        connection, session.assistant = session.assistant, None
        connection.disconnect()
        return calls(("preview_operations", {"operations": [{"op": "set_scenario", "args": {"seed": 5}}]}))

    endpoint(disconnect_then_answer)
    connect(client, session_id)
    refused = send(client, session_id, "Set the seed to 5.")
    assert refused.status_code == 409
    assert refused.json()["reason"] == "assistant_not_connected"
    # The tool call that arrived after the disconnect was not executed.
    assert session.previews == {}


def test_connection_cannot_be_copied_or_pickled(client: TestClient) -> None:
    session_id = open_session(client, "blank_v3")
    connect(client, session_id)
    connection = store.get(session_id).assistant
    for target in (connection, connection._adapter):
        with pytest.raises(TypeError):
            pickle.dumps(target)
        with pytest.raises(TypeError):
            copy.deepcopy(target)


# ------------------------------------------------------------------ refusals


def test_unsupported_provider_kind_is_refused(client: TestClient) -> None:
    session_id = open_session(client, "blank_v3")
    for kind in ("anthropic", "", None, 7):
        refused = connect(client, session_id, provider_kind=kind)
        assert refused.status_code == 400
        body = refused.json()
        assert body["ok"] is False and body["reason"] == "unsupported_provider_kind"
        assert body["supported_provider_kinds"] == ["openai_compatible"]
        assert FAKE_KEY not in refused.text
    assert store.get(session_id).assistant is None
    assert client.get(f"/session/{session_id}/assistant").json()["connected"] is False


@pytest.mark.parametrize("overrides, named", [
    ({"api_key": ""}, "api_key"),
    ({"api_key": None}, "api_key"),
    ({"base_url": "   "}, "base_url"),
    ({"model": 12}, "model"),
    ({"api_key": "two words"}, "api_key"),
    ({"api_key": "line\nbreak"}, "api_key"),
    ({"base_url": "ftp://models.example.test/v1"}, "base_url"),
    ({"base_url": "models.example.test/v1"}, "base_url"),
    ({"base_url": f"https://user:{FAKE_KEY}@models.example.test/v1"}, "base_url"),
    ({"base_url": f"https://models.example.test/v1?api-key={FAKE_KEY}"}, "base_url"),
    ({"organization": "acme"}, "provider_kind"),
])
def test_connect_refuses_a_bad_request_without_repeating_it(
        client: TestClient, overrides: dict[str, Any], named: str) -> None:
    session_id = open_session(client, "blank_v3")
    refused = connect(client, session_id, **overrides)
    assert refused.status_code == 400, refused.text
    body = refused.json()
    assert body["ok"] is False and body["reason"] == "invalid_request"
    assert named in refused.text
    assert FAKE_KEY not in refused.text
    assert store.get(session_id).assistant is None


def test_a_malformed_body_is_refused_without_echoing_the_key(client: TestClient) -> None:
    """The routes read the body by hand, so the framework's validation error,
    which repeats the input, is never produced for a body that holds the key."""
    session_id = open_session(client, "blank_v3")
    for content in (json.dumps(FAKE_KEY), json.dumps([{"api_key": FAKE_KEY}]),
                    '{"api_key": "' + FAKE_KEY + '"', FAKE_KEY):
        refused = client.post(f"/session/{session_id}/assistant/connect", content=content,
                              headers={"Content-Type": "application/json"})
        assert refused.status_code == 400
        assert refused.json()["reason"] == "invalid_request"
        assert FAKE_KEY not in refused.text
    assert store.get(session_id).assistant is None


def test_message_requires_a_connection_a_session_and_text(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    fake = endpoint(says("Hello."))
    assert send(client, "sess_missing", "Hello.").status_code == 404
    assert connect(client, "sess_missing").status_code == 404
    session_id = open_session(client, "blank_v3")
    refused = send(client, session_id, "Hello.")
    assert refused.status_code == 409 and refused.json()["reason"] == "assistant_not_connected"
    connect(client, session_id)
    for body in ({}, {"text": ""}, {"text": 5}, {"text": "x" * (assistant_mod.MAX_USER_TEXT + 1)},
                 {"text": "Hello.", "yaml_text": "a: 1"}):
        bad = client.post(f"/session/{session_id}/assistant/message", json=body)
        assert bad.status_code == 400 and bad.json()["reason"] == "invalid_request"
    assert fake.requests == []


def test_upstream_401_is_relayed_with_the_key_scrubbed(
        client: TestClient, endpoint: Callable[..., FakeEndpoint],
        caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    session_id = open_session(client, "blank_v3")
    endpoint(httpx.Response(401, json={"error": {
        "message": f"Incorrect API key provided: {FAKE_KEY}. Authorization: Bearer {FAKE_KEY}",
        "type": "invalid_request_error"}}))
    connect(client, session_id)
    refused = send(client, session_id, "Hello.")
    assert refused.status_code == 502
    body = refused.json()
    assert body["ok"] is False and body["reason"] == "assistant_upstream_error"
    assert body["upstream_status"] == 401
    assert "401" in body["message"]
    assert "Incorrect API key provided: [redacted]" in body["upstream_detail"]
    assert FAKE_KEY not in refused.text
    assert FAKE_KEY not in caplog.text
    # The failed message is not kept; the connection stays usable.
    status = client.get(f"/session/{session_id}/assistant").json()
    assert status["connected"] is True and status["message_count"] == 0


def test_upstream_failures_are_structured_502(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    session_id = open_session(client, "blank_v3")
    connect(client, session_id)

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"connection refused (Bearer {FAKE_KEY})", request=request)

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    for step in (unreachable, slow, httpx.Response(200, text="<html>not json</html>"),
                 httpx.Response(200, json={"choices": []}),
                 httpx.Response(200, json={"choices": [{"message": "text"}]}),
                 httpx.Response(307, headers={"Location": "https://elsewhere.example.test/v1"}),
                 httpx.Response(500, text="upstream exploded")):
        fake = endpoint(step)
        refused = send(client, session_id, "Hello.")
        assert refused.status_code == 502, refused.text
        assert refused.json()["reason"] == "assistant_upstream_error"
        assert FAKE_KEY not in refused.text
        # One request, to the configured endpoint: a redirect is not followed.
        assert [r["url"] for r in fake.requests] == [BASE_URL + "/chat/completions"]


def test_a_model_that_answers_yaml_produces_no_preview(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    session_id = open_session(client)
    before = client.get(f"/session/{session_id}").json()
    replacement = "```yaml\nconfig_version: v0\nscenario:\n  id: prototype_vendor_pop_v1\n  seed: 31337\n```"
    endpoint(says("Here is the new world:\n" + replacement))
    connect(client, session_id)
    answer = send(client, session_id, "Rewrite my world.").json()

    assert answer["reply"].endswith(replacement)
    assert answer["proposals"] == [] and answer["preview"] is None
    assert answer["tool_calls"] == [] and answer["rounds"] == 1
    state = client.get(f"/session/{session_id}").json()
    assert state["pending_previews"] == []
    assert state["document"]["yaml_text"] == before["document"]["yaml_text"]
    assert state["revision"] == before["revision"] and state["dirty"] is False


def test_a_refused_batch_is_told_to_the_model_and_is_not_a_proposal(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    session_id = open_session(client)
    fake = endpoint(
        calls(("preview_operations", {"operations": [{"op": "write_yaml", "args": {"text": "a: 1"}}]}),
              ("preview_operations", {"operations": [{"op": "set_scenario", "args": {"sead": 1}}]}),
              ("preview_operations", {"yaml": "a: 1"}),
              ("preview_operations", "{not json"),
              ("apply_preview", {"preview_id": "prev_x", "confirm": True})),
        says("That was refused."))
    connect(client, session_id)
    answer = send(client, session_id, "Do something odd.").json()
    assert answer["proposals"] == [] and answer["preview"] is None
    assert len(answer["tool_calls"]) == 5

    unknown_op, unknown_arg, no_batch, bad_json, no_apply = tool_results(fake.requests[1])
    assert unknown_op["reason"] == "operation_refused"
    assert unknown_op["refusal"]["reason"] == "unknown_operation"
    assert unknown_arg["refusal"]["reason"] == "unknown_argument"
    assert unknown_arg["refusal"]["operation"] == "set_scenario"
    assert no_batch["reason"] == "operation_refused" and no_batch["refusal"]["reason"] == "empty_batch"
    assert bad_json["reason"] == "invalid_arguments"
    # There is no apply tool: confirming stays the user's action.
    assert no_apply["reason"] == "unknown_tool"
    assert no_apply["tools"] == ["get_entity", "describe_operations", "preview_operations"]
    state = client.get(f"/session/{session_id}").json()
    assert state["pending_previews"] == [] and state["revision"] == 0


def test_a_preview_with_hard_errors_carries_the_loader_codes(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    """The assistant cites the codes of the preview; it does not decide validity."""
    session_id = open_session(client)
    operations = [{"op": "set_scenario", "args": {"start_date": "not-a-date"}}]
    fake = endpoint(calls(("preview_operations", {"operations": operations})),
                    says("The preview has E_START_DATE_INVALID."))
    connect(client, session_id)
    answer = send(client, session_id, "Set a bad start date.").json()
    (proposal,) = answer["proposals"]
    assert proposal["valid"] is False and "E_START_DATE_INVALID" in proposal["error_codes"]
    assert answer["preview"]["valid"] is False
    (told,) = tool_results(fake.requests[1])
    assert told["valid"] is False
    assert "E_START_DATE_INVALID" in [row["code"] for row in told["errors"]["listed"]]
    assert told["errors"]["count"] == len(answer["preview"]["validation"]["errors"])


def test_the_loop_stops_at_the_round_limit(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    session_id = open_session(client, "blank_v3")
    fake = endpoint(calls(("describe_operations", {"names": ["set_scenario"]})))
    connect(client, session_id)
    answer = send(client, session_id, "Loop forever.").json()
    assert answer["rounds"] == assistant_mod.MAX_ROUNDS == len(fake.requests)
    assert answer["stopped"] == "round_limit"
    assert answer["reply"] == assistant_mod.ROUND_LIMIT_NOTE
    # The calls of the last answer were not executed.
    assert len(answer["tool_calls"]) == assistant_mod.MAX_ROUNDS - 1

    # The kept conversation is well formed: every tool result follows its call.
    fake = endpoint(says("Fine."))
    assert send(client, session_id, "And now?").json()["stopped"] == "completed"
    messages = fake.requests[0]["body"]["messages"]
    open_calls: set[str] = set()
    for message in messages:
        if message["role"] == "assistant":
            assert not open_calls
            open_calls = {c["id"] for c in message.get("tool_calls") or []}
        elif message["role"] == "tool":
            open_calls.remove(message["tool_call_id"])
    assert not open_calls and messages[-1] == {"role": "user", "content": "And now?"}


def test_too_many_tool_calls_in_one_answer_are_refused(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    session_id = open_session(client, "blank_v3")
    count = assistant_mod.MAX_TOOL_CALLS_PER_ROUND + 2
    batch = {"operations": [{"op": "set_scenario", "args": {"seed": 3}}]}
    fake = endpoint(calls(*[("preview_operations", batch)] * count), says("Done."))
    connect(client, session_id)
    answer = send(client, session_id, "Many previews.").json()
    assert len(answer["proposals"]) == assistant_mod.MAX_TOOL_CALLS_PER_ROUND
    results = tool_results(fake.requests[1])
    assert len(results) == count
    assert [r.get("reason") for r in results[-2:]] == ["too_many_tool_calls"] * 2
    # The response carries the last preview that is still pending.
    assert answer["preview"]["preview_id"] == answer["proposals"][-1]["preview_id"]


def test_conversation_is_trimmed_by_whole_turns(
        client: TestClient, endpoint: Callable[..., FakeEndpoint],
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(assistant_mod, "MAX_HISTORY_MESSAGES", 6)
    session_id = open_session(client, "blank_v3")
    fake = endpoint(*[step for _ in range(4) for step in (
        calls(("describe_operations", {"names": ["set_scenario"]})), says("Described."))])
    connect(client, session_id)
    for n in range(4):
        assert send(client, session_id, f"Turn {n}.").status_code == 200
    kept = store.get(session_id).assistant._messages
    # Four messages per turn: only the last turn fits under six with a whole turn dropped.
    assert [m["role"] for m in kept] == ["user", "assistant", "tool", "assistant"]
    assert kept[0]["content"] == "Turn 3."
    sent = fake.requests[-2]["body"]["messages"]
    assert sent[1] == {"role": "user", "content": "Turn 2."}
