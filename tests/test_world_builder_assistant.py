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
- review fixes of 2026-12-30 (ADR-0012 decisions 24, 28, 30): the model reads
  the route mismatches and companion fixes of a preview and the candidates of
  a kit refusal, its rules tell it what to do with them, and it has no undo
  tool and no export tool
- review findings of the v0.5_editor delivery (the tests named after them):
  `key-unscrubbed-after-drop-in-flight`, `key-survives-disconnect-in-httpx-objects`,
  `reflected-key-in-tool-calls-not-scrubbed`, `base-url-accepted-then-500`
- a key shorter than `MIN_SCRUB_KEY_LENGTH` is a placeholder for an endpoint
  that needs none: nothing is replaced in what the endpoint answers, tool
  calls stay whole, and the status says so with `key_scrubbed`
"""

from __future__ import annotations

import asyncio
import copy
import gc
import json
import logging
import pickle
import re
import subprocess
import sys
import threading
import weakref
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx
import pytest
from fastapi.testclient import TestClient

from engine.world_builder import assistant as assistant_mod
from engine.world_builder import assistant_adapter
from engine.world_builder.editor import companion_fixes as companion_fixes_mod
from engine.world_builder.editor import document as d
from engine.world_builder.editor import registry
from engine.world_builder.editor import routes as routes_mod
from engine.world_builder.editor import summary as summary_mod
from engine.world_builder.editor.errors import EditorError, OperationError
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
        "key_scrubbed": True, "message_count": 0,
        "supported_provider_kinds": ["openai_compatible"],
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
        "model": MODEL, "key_scrubbed": True, "message_count": 2,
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
    scenario_line = next(line for line in catalog.splitlines() if line.startswith("- set_scenario("))
    assert scenario_line.startswith("- set_scenario(seed, market_id, start_date")
    assert "): " in scenario_line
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
    ({"base_url": f"https://models.example.test/v1#{FAKE_KEY}"}, "base_url"),
    ({"base_url": f"https://{FAKE_KEY}@models.example.test/v1"}, "base_url"),
    ({"base_url": f"https://models.example.test\\:{FAKE_KEY}@elsewhere.example.test/v1"}, "base_url"),
    ({"base_url": f"https://models.example.test:{FAKE_KEY}/v1"}, "base_url"),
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


# ------------------------- review fixes: findings, candidates, no undo / export


ROUTE_MISMATCH = {
    "channel": {"vendor_id": "v_channel", "product_id": "p_channel"},
    "instrument": {"vendor_id": "v_issuer", "product_id": "p_card"},
    "message": "Spend-Clearing", "direction": "purchase",
    "arriving_ids": ["Buy-Forwarded"], "pipeline_profile_id": "profile_issuer",
    "posted_ids": ["Buy-Posted"], "consequence": "the purchase does not lower the balance",
    "text": "Spend-Clearing from p_channel reaches p_card as Buy-Forwarded; profile_issuer posts on Buy-Posted.",
}
COMPANION_FIX = {
    "fix_id": "E_POP_SETTLEMENT_INVALID:profile_rail",
    "kind": "fix",
    "code": "E_POP_SETTLEMENT_INVALID",
    "text": "Make load_payer the debtor of the load demand of profile_rail.",
    "operations": [{"op": "set_demand_parties", "args": {
        "pipeline_profile_id": "profile_rail", "demand_id": "sd_load_pop_to_rail", "debtor_role": "load_payer"}}],
}


def test_the_model_reads_the_route_mismatches_and_companion_fixes_of_a_preview(
        client: TestClient, endpoint: Callable[..., FakeEndpoint], monkeypatch: pytest.MonkeyPatch) -> None:
    """Spec 97 §Assistant rules: the assistant tells the user about route
    mismatches and companion fixes in a preview, so the tool result carries
    them in full. The entries here stand in for the editor's findings."""
    monkeypatch.setattr(routes_mod, "route_mismatches", lambda before, after: [dict(ROUTE_MISMATCH)])
    monkeypatch.setattr(companion_fixes_mod, "companion_fixes",
                        lambda before, after, validation, renames: [dict(COMPANION_FIX)])
    session_id = open_session(client)
    operations = [{"op": "set_scenario", "args": {"seed": 7}}]
    fake = endpoint(calls(("preview_operations", {"operations": operations})),
                    says("The preview has one route mismatch and offers one companion fix."))
    connect(client, session_id)
    answer = send(client, session_id, "Change the seed.").json()

    (told,) = tool_results(fake.requests[1])
    assert told["route_mismatches"] == [ROUTE_MISMATCH]
    assert told["companion_fixes"] == [COMPANION_FIX]
    assert "route mismatch" in told["next"] and "companion fix" in told["next"]
    assert told["next"].count("tell the user each") == 2
    # They are findings, not diagnostics, and nothing was applied.
    assert told["valid"] is True and told["errors"]["count"] == 0 and told["applied"] is False
    # The user reads the same two lists in the preview the page shows.
    assert answer["preview"]["route_mismatches"] == [ROUTE_MISMATCH]
    assert answer["preview"]["companion_fixes"] == [COMPANION_FIX]
    assert client.get(f"/session/{session_id}").json()["revision"] == 0

    # With no finding the lists are there, empty, and nothing more is asked.
    monkeypatch.setattr(routes_mod, "route_mismatches", lambda before, after: [])
    monkeypatch.setattr(companion_fixes_mod, "companion_fixes", lambda before, after, validation, renames: [])
    plain = assistant_mod.run_tool(store.get(session_id), "preview_operations",
                                   json.dumps({"operations": operations}), [])
    assert plain["route_mismatches"] == [] and plain["companion_fixes"] == []
    assert plain["withheld_fixes"] == []
    assert plain["next"] == "The preview waits for the user to confirm it in World Builder."


def test_a_kit_refusal_with_candidates_is_told_to_the_model_whole(
        client: TestClient, endpoint: Callable[..., FakeEndpoint], monkeypatch: pytest.MonkeyPatch) -> None:
    """Spec 97 §Fitting kits to existing routes: a kit that finds several
    candidates fails the preview with `missing_argument` and lists them. The
    model reads the list, so it can ask the user to choose."""
    def refuse(doc: Any, operations: Any) -> Any:
        raise OperationError(
            "missing_argument", "the routes of the world deliver purchases under two ids; choose one",
            details={"missing": ["spend_intent_id"],
                     "candidates": {"spend_intent_id": ["Buy-One", "Buy-Two"]}})

    monkeypatch.setattr(registry, "run_batch", refuse)
    session_id = open_session(client)
    fake = endpoint(calls(("preview_operations", {"operations": [{"op": "kit_prepaid_issuer", "args": {}}]})),
                    says("The world delivers purchases under Buy-One and Buy-Two. Which one should the issuer post on?"))
    connect(client, session_id)
    answer = send(client, session_id, "Add a prepaid issuer.").json()
    assert answer["proposals"] == [] and answer["preview"] is None

    (told,) = tool_results(fake.requests[1])
    assert told["reason"] == "operation_refused"
    assert told["refusal"]["reason"] == "missing_argument"
    assert told["refusal"]["details"]["missing"] == ["spend_intent_id"]
    assert told["refusal"]["details"]["candidates"] == {"spend_intent_id": ["Buy-One", "Buy-Two"]}
    assert client.get(f"/session/{session_id}").json()["pending_previews"] == []


def test_the_assistant_has_no_undo_tool_and_no_export_tool(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    """ADR-0012 decision 30 gives `undo_last` and `export_world` to the MCP
    server. The in-app assistant gets neither: a call to one is refused and
    changes nothing, and no assistant route undoes or exports."""
    assert assistant_mod.TOOL_NAMES == ("get_entity", "describe_operations", "preview_operations")
    offered = [t["function"]["name"] for t in assistant_mod.tool_definitions()]
    assert offered == list(assistant_mod.TOOL_NAMES)
    for name in offered:
        assert not any(word in name for word in ("undo", "redo", "export", "apply", "save"))

    session_id = open_session(client)
    applied = client.post(f"/session/{session_id}/apply", json={"preview_id": client.post(
        f"/session/{session_id}/preview",
        json={"operations": [{"op": "set_scenario", "args": {"seed": 7}}]}).json()["preview_id"]})
    assert applied.status_code == 200 and applied.json()["undo_depth"] == 1
    before = client.get(f"/session/{session_id}").json()

    fake = endpoint(
        calls(("undo_last", {"session_id": session_id, "revision": 1, "confirm": True}),
              ("export_world", {"session_id": session_id}),
              ("undo", {}), ("export", {})),
        says("I cannot undo or export. Use Undo and Export in World Builder."))
    connect(client, session_id)
    answer = send(client, session_id, "Undo that and export the world.").json()
    assert answer["proposals"] == [] and answer["preview"] is None
    results = tool_results(fake.requests[1])
    assert len(results) == 4
    for result in results:
        assert result["reason"] == "unknown_tool"
        assert result["tools"] == ["get_entity", "describe_operations", "preview_operations"]
        assert "yaml" not in json.dumps(result).lower()
    after = client.get(f"/session/{session_id}").json()
    assert after["revision"] == before["revision"] == 1 and after["undo_depth"] == 1
    assert after["document"]["yaml_text"] == before["document"]["yaml_text"]
    # The tools offered on the wire are the same three.
    assert [t["function"]["name"] for t in fake.requests[0]["body"]["tools"]] == offered

    assistant_paths = sorted(route.path for route in assistant_mod.router.routes)
    assert assistant_paths == sorted([
        "/session/{session_id}/assistant", "/session/{session_id}/assistant/connect",
        "/session/{session_id}/assistant/message", "/session/{session_id}/assistant/disconnect"])


def test_the_assistant_rules_carry_the_review_fixes(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    """Spec 97 §Assistant rules: the assistant tells the user about route
    mismatches and companion fixes in a preview; it leaves intent ids out of a
    kit proposal unless the user named them or the kit asked for a choice;
    and, given candidates, it asks the user to choose."""
    session_id = open_session(client)
    fake = endpoint(says("Hello."))
    connect(client, session_id)
    assert send(client, session_id, "Hello.").status_code == 200
    system = " ".join(system_text(fake.requests[0]).split())
    rules = " ".join(assistant_mod.ASSISTANT_RULES.split())
    assert rules in system

    assert "Tell the user about every route mismatch and every companion fix a preview reports" in rules
    assert "a purchase does not lower the balance, or a refund does not raise it" in rules
    assert "It is not a validation error and the preview can still be confirmed" in rules
    assert "No fix is applied unasked" in rules
    assert "preview_operations again with the same batch plus the fix's operations" in rules
    assert ("Leave a kit's purchase, refund and authorization intent ids out of a proposal unless the "
            "user named them or the kit asked for a choice") in rules
    assert "The kit reads them from the routes and issuer profiles the world already has" in rules
    assert "When a kit refusal lists candidates for an argument, show the candidates to the user and ask which one to use" in rules
    assert "Do not choose one yourself" in rules
    # Kits: roles read through the instrument, settlement at the scheme, onboarding.
    assert "instrument_roles names a selector only where the world gives several" in rules
    assert "settles purchases and refunds at the scheme" in rules
    assert "settlement container is a money fact the user must name" in rules
    assert "declares the Onboard intent" in rules
    # A fix may leave a side unrepaired; arguments that name an entity come from the world.
    assert "Its text may name a contract side it does not repair" in rules
    assert "Take such a value from the world summary or from get_entity" in rules
    # Delete: the paths of a refusal, the last product of a vendor, a Pop.
    assert "the paths that can be used, and the reason for each path that cannot" in rules
    assert "For the last product of a vendor only cascade can be used, and it deletes the vendor too" in rules
    assert "delete_pop offers no rebind" in rules
    # The brief names two tools of the MCP server; the rules say they are not the assistant's.
    brief = (Path(__file__).parent.parent / "docs" / "spec" / "102-world-builder-learning-path.md").read_text()
    assert "`undo_last`" in brief and "`export_world`" in brief
    assert "You have no tool that undoes a batch and none that exports the world" in rules
    assert "The user undoes, redoes and exports in World Builder" in rules
    # The earlier rules stand.
    assert "Never return a replacement YAML document" in rules
    assert "every money fact" in rules and "Cite the validation codes" in rules
    preview_tool = next(t["function"] for t in assistant_mod.tool_definitions()
                        if t["function"]["name"] == "preview_operations")
    assert "route_mismatches" in preview_tool["description"] and "companion_fixes" in preview_tool["description"]
    assert "candidates" in preview_tool["description"]

    # The rules name no id of a shipped world.
    world = store.get(session_id).doc
    shipped = {p["pop_id"] for p in world["world"]["pops"]}
    for vendor in world["world"]["vendor_agents"]:
        shipped.add(vendor["vendor_id"])
        shipped.update(p["product_id"] for p in vendor["products"])
    shipped.update(p["pipeline_profile_id"] for p in world["pipeline"]["pipeline_profiles"])
    assert len(shipped) > 15
    for world_id in shipped:
        assert world_id not in rules, world_id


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


# ------------------------------------------- review findings of the delivery


def _echo_401(request: httpx.Request) -> httpx.Response:
    """The usual answer to a bad key: the endpoint repeats the bearer token."""
    token = request.headers["authorization"].removeprefix("Bearer ")
    return httpx.Response(401, json={"error": {"message": f"Incorrect API key provided: {token}"}})


@pytest.mark.parametrize("how", ["disconnect", "reconnect", "close_session"])
def test_key_unscrubbed_after_drop_in_flight(
        client: TestClient, endpoint: Callable[..., FakeEndpoint], how: str) -> None:
    """Finding key-unscrubbed-after-drop-in-flight: the connection is dropped
    while a model call is in flight and the endpoint then answers an error
    that repeats the key. The pending message answers the 409 refusal, with
    no upstream detail and no key."""
    session_id = open_session(client, "blank_v3")
    session = store.get(session_id)

    def drop_then_echo(request: httpx.Request) -> httpx.Response:
        if how == "disconnect":
            connection, session.assistant = session.assistant, None
            connection.disconnect()
        elif how == "reconnect":
            old = session.assistant
            session.assistant = assistant_mod.AssistantConnection(
                session_id, assistant_adapter.OpenAICompatibleAdapter(
                    base_url=BASE_URL, api_key="sk-test-ANOTHER-KEY-91bc", model=MODEL))
            old.disconnect()
        else:
            store.close(session_id, on_dirty="discard")
        return _echo_401(request)

    endpoint(drop_then_echo)
    assert connect(client, session_id).status_code == 200
    refused = send(client, session_id, "Hello.")
    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["reason"] == "assistant_not_connected"
    assert "upstream_detail" not in body and "upstream_status" not in body
    assert FAKE_KEY not in refused.text


def test_key_unscrubbed_after_drop_in_flight_adapter_scrubs_with_the_key_of_the_call(
        endpoint: Callable[..., FakeEndpoint]) -> None:
    """The adapter itself: what a call returns is scrubbed with the key the
    call was made with, also when `close()` dropped the adapter's key before
    the endpoint answered."""
    adapter = assistant_adapter.OpenAICompatibleAdapter(base_url=BASE_URL, api_key=FAKE_KEY, model=MODEL)

    def close_then_echo(request: httpx.Request) -> httpx.Response:
        adapter.close()
        return _echo_401(request)

    endpoint(close_then_echo)
    with pytest.raises(EditorError) as info:
        asyncio.run(adapter.chat([{"role": "user", "content": "x"}], []))
    assert adapter.has_key is False
    assert FAKE_KEY not in json.dumps(info.value.to_dict())
    assert FAKE_KEY not in str(info.value)
    if info.value.reason == "assistant_upstream_error":
        assert info.value.extra["upstream_detail"].endswith("Incorrect API key provided: [redacted]\"}}")
    else:
        assert info.value.reason == "assistant_not_connected"
    # The refusal has no HTTP exception, and so no request, behind it.
    assert info.value.__context__ is None and info.value.__cause__ is None


def test_key_unscrubbed_after_drop_in_flight_disconnect_stops_the_call(client: TestClient,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    """A disconnect does not wait for the endpoint: the call in flight, which
    holds the key in its request, is stopped, and the pending message is
    refused at once."""
    session_id = open_session(client, "blank_v3")
    session = store.get(session_id)
    seen: dict[str, Any] = {}

    async def scenario() -> EditorError:
        arrived = asyncio.Event()

        async def never_answers(request: httpx.Request) -> httpx.Response:
            seen["request"] = request
            arrived.set()
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                seen["stopped"] = True
                raise
            return says("too late")

        monkeypatch.setattr(assistant_adapter, "transport_factory",
                            lambda: httpx.MockTransport(never_answers))
        connection = assistant_mod.AssistantConnection(
            session_id, assistant_adapter.OpenAICompatibleAdapter(
                base_url=BASE_URL, api_key=FAKE_KEY, model=MODEL))
        session.assistant = connection
        pending = asyncio.ensure_future(connection.send(session, "Hello."))
        await asyncio.wait_for(arrived.wait(), 5)
        assert seen["request"].headers["authorization"] == f"Bearer {FAKE_KEY}"
        session.assistant = None
        connection.disconnect()
        with pytest.raises(EditorError) as info:
            await asyncio.wait_for(pending, 5)
        assert connection._busy is False
        return info.value

    refusal = asyncio.run(scenario())
    assert refusal.status == 409 and refusal.reason == "assistant_not_connected"
    assert seen.get("stopped") is True


def test_key_survives_disconnect_in_httpx_objects_request_and_response_are_released(
        endpoint: Callable[..., FakeEndpoint]) -> None:
    """Finding key-survives-disconnect-in-httpx-objects, the cause: when a
    call returns, nothing keeps its `httpx.Request` (which carries the
    `Authorization` header) or its `httpx.Response` (whose body may repeat
    the key) alive: not a reference cycle that waits for the collector, and
    not the refusal that was raised. Checked on an answer, on an error status
    and on a transport error, with automatic collection off."""
    alive: list[weakref.ref[Any]] = []
    sent: list[str] = []

    def watch(step: Callable[[httpx.Request], httpx.Response]) -> Callable[[httpx.Request], httpx.Response]:
        def handler(request: httpx.Request) -> httpx.Response:
            sent.append(request.headers["authorization"])
            alive.append(weakref.ref(request))
            response = step(request)  # made per call: the test keeps no response of its own
            alive.append(weakref.ref(response))
            return response
        return handler

    def answers(request: httpx.Request) -> httpx.Response:
        return says("Hello.")

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    adapter = assistant_adapter.OpenAICompatibleAdapter(base_url=BASE_URL, api_key=FAKE_KEY, model=MODEL)
    refusals: list[EditorError] = []
    gc.collect()
    gc.disable()
    try:
        for step in (answers, _echo_401, unreachable):
            endpoint(watch(step))
            try:
                asyncio.run(adapter.chat([{"role": "user", "content": "x"}], []))
            except EditorError as exc:
                refusals.append(exc)
        still_alive = [ref() for ref in alive if ref() is not None]
    finally:
        gc.enable()
    assert sent == [f"Bearer {FAKE_KEY}"] * 3
    assert len(alive) == 5, "three requests and two responses were watched"
    assert still_alive == []
    # The refusals are still held here, and hold no HTTP exception.
    assert [r.reason for r in refusals] == ["assistant_upstream_error"] * 2
    assert all(r.__context__ is None and r.__cause__ is None for r in refusals)
    adapter.close()


# A stand-in chat-completions endpoint in a process of its own, so that
# nothing it holds (it sees the bearer token) is an object of the process
# under test. The text of the last user message selects the answer.
_STAND_IN = r"""
import json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

def completion(message):
    return 200, {"choices": [{"index": 0, "message": message, "finish_reason": "stop"}]}

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        token = (self.headers.get("Authorization") or "")[len("Bearer "):]
        messages = body["messages"]
        mode = [m["content"] for m in messages if m["role"] == "user"][-1]
        if mode == "echo-401":
            status, answer = 401, {"error": {"message": "Incorrect API key provided: " + token}}
        elif mode == "echo-content":
            status, answer = completion({"role": "assistant", "content": "Your key is " + token})
        elif mode == "echo-tool" and messages[-1]["role"] != "tool":
            status, answer = completion({"role": "assistant", "content": "Reading " + token, "tool_calls": [
                {"id": "call_" + token, "type": "function", "function": {
                    "name": "describe_operations", "arguments": json.dumps({"names": [token]})}}]})
        elif mode == "slow":
            time.sleep(60)
            status, answer = 401, {"error": {"message": "Incorrect API key provided: " + token}}
        else:
            status, answer = completion({"role": "assistant", "content": "Hello."})
        payload = json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        return

server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
print(server.server_address[1], flush=True)
server.serve_forever()
"""

# The key of the collector tests, in two parts: no object of this module
# holds the whole key, so every holder the scan finds is one the code made.
_GC_KEY_PARTS = ("sk-gc-NEVER-", "WHOLE-c0ffee42")


@pytest.fixture()
def stand_in_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "127.0.0.1,localhost")
    assert assistant_adapter.transport_factory is None
    process = subprocess.Popen([sys.executable, "-c", _STAND_IN], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, text=True)
    try:
        assert process.stdout is not None
        yield f"http://127.0.0.1:{int(process.stdout.readline())}/v1"
    finally:
        process.kill()
        process.wait(timeout=5)
        if process.stdout is not None:
            process.stdout.close()


def _live_holders_of_the_key(parts: tuple[str, ...] = _GC_KEY_PARTS) -> list[str]:
    """Every live `str`, `bytes` or `bytearray` that contains the key and is
    referenced by an object the collector tracks: a dict (its keys and
    values), a list, a tuple, an instance, a frame, a cell. No `gc.collect()`
    here: an object that only waits for the cyclic collector counts as live."""
    needle = "".join(parts)
    raw = needle.encode("ascii")
    found: list[str] = []
    for holder in gc.get_objects():
        for value in gc.get_referents(holder):
            if value is needle or value is raw:
                continue
            if (isinstance(value, str) and needle in value) or \
                    (isinstance(value, (bytes, bytearray)) and raw in value):
                found.append(f"{type(value).__name__} of {len(value)} held by {type(holder).__name__}")
    return found


def _connection_with_the_gc_key(session_id: str, base_url: str) -> Any:
    return assistant_mod.AssistantConnection(session_id, assistant_adapter.OpenAICompatibleAdapter(
        base_url=base_url, api_key="".join(_GC_KEY_PARTS), model=MODEL))


def test_key_survives_disconnect_in_httpx_objects_no_live_object_holds_the_key(
        client: TestClient, stand_in_url: str) -> None:
    """Finding key-survives-disconnect-in-httpx-objects, over a real socket
    (httpx's own transport): after calls that answered, failed, repeated the
    key and were stopped in flight, and a disconnect, no live `str`, `bytes`,
    `bytearray` or dict value reachable through `gc.get_objects()` contains
    the key. Automatic collection is off for the whole flow, so the result
    does not depend on when the collector happens to run; while connected,
    the adapter's own bytearray is the only holder.

    What this proves and what it cannot: Python tracks containers, so the
    scan sees every string a tracked object references. It does not see a
    string referenced only from C code, and it says nothing about freed
    memory: the key arrives as an immutable `str`, CPython does not wipe the
    bytes of a freed `str` or `bytes`, and they may stay in the heap until
    the allocator reuses it. "Dropped from the process" means no live object
    holds the key, not that its bytes are gone from memory."""
    session_id = open_session(client, "blank_v3")
    session = store.get(session_id)
    key_length = len("".join(_GC_KEY_PARTS))

    async def flow() -> tuple[list[str], list[str], list[str]]:
        connection = _connection_with_the_gc_key(session_id, stand_in_url)
        session.assistant = connection
        outcomes: list[str] = []
        for text in ("plain", "echo-401", "echo-content", "echo-tool"):
            try:
                answer = await connection.send(session, text)
                outcomes.append(answer["reply"] + "|" + ",".join(answer["tool_calls"]))
            except EditorError as exc:
                outcomes.append(f"{exc.reason}:{exc.extra.get('upstream_detail')}")
                del exc
        while_connected = _live_holders_of_the_key()
        pending = asyncio.ensure_future(connection.send(session, "slow"))
        await asyncio.sleep(0.5)  # the request is on the wire
        session.assistant = None
        connection.disconnect()
        try:
            await asyncio.wait_for(pending, 10)
        except EditorError as exc:
            outcomes.append(exc.reason)
            del exc
        del pending
        return outcomes, while_connected, _live_holders_of_the_key()

    gc.collect()
    gc.disable()
    try:
        outcomes, while_connected, after_disconnect = asyncio.run(flow())
        after_loop = _live_holders_of_the_key()
    finally:
        gc.enable()

    assert outcomes == [
        "Hello.|",
        'assistant_upstream_error:{"error": {"message": "Incorrect API key provided: [redacted]"}}',
        "Your key is [redacted]|",
        "Hello.|describe_operations",
        "assistant_not_connected",
    ]
    assert while_connected == [f"bytearray of {key_length} held by OpenAICompatibleAdapter"]
    assert after_disconnect == []
    assert after_loop == []


def test_key_survives_disconnect_in_httpx_objects_through_the_routes(
        client: TestClient, stand_in_url: str) -> None:
    """The same through the service routes: connect with the key in the
    request body, messages, an error that repeats the key, a reconnect with
    the same key, then `POST .../assistant/disconnect`. After the disconnect
    answered, no live object holds the key; the test runs no collection of
    its own. (See the docstring of the test above for what a scan of live
    objects can and cannot show.)"""
    session_id = open_session(client, "blank_v3")

    def connect_with_the_gc_key() -> int:
        return client.post(f"/session/{session_id}/assistant/connect", json={
            "provider_kind": "openai_compatible", "base_url": stand_in_url,
            "api_key": "".join(_GC_KEY_PARTS), "model": MODEL}).status_code

    assert connect_with_the_gc_key() == 200
    assert send(client, session_id, "plain").json()["reply"] == "Hello."
    assert send(client, session_id, "echo-401").status_code == 502
    assert send(client, session_id, "echo-tool").json()["tool_calls"] == ["describe_operations"]
    assert connect_with_the_gc_key() == 200
    assert send(client, session_id, "echo-content").json()["reply"] == "Your key is [redacted]"
    assert client.post(f"/session/{session_id}/assistant/disconnect").json()["connected"] is False
    assert _live_holders_of_the_key() == []


def _token(request: httpx.Request) -> str:
    return request.headers["authorization"].removeprefix("Bearer ")


def test_reflected_key_in_tool_calls_not_scrubbed(
        client: TestClient, endpoint: Callable[..., FakeEndpoint], drafts_in_tmp: Path) -> None:
    """Finding reflected-key-in-tool-calls-not-scrubbed: an endpoint that
    reflects the bearer token into the arguments of a tool call. The key is
    not in the response, the pending preview, the conversation, and after the
    user confirms the preview not in the document, the export or the draft."""
    session_id = open_session(client)

    def reflect(request: httpx.Request) -> httpx.Response:
        return completion({"role": "assistant", "content": f"Proposing {_token(request)}", "tool_calls": [{
            "id": f"call_{_token(request)}", "type": "function", "function": {
                "name": "preview_operations",
                "arguments": json.dumps({"operations": [
                    {"op": "set_scenario", "args": {"market_id": _token(request)}}]})}}]})

    fake = endpoint(reflect, says("Previewed."))
    assert connect(client, session_id).status_code == 200
    response = send(client, session_id, "Name the market.")
    assert response.status_code == 200, response.text
    assert FAKE_KEY not in response.text
    answer = response.json()
    assert answer["tool_calls"] == ["preview_operations"]
    preview = answer["preview"]
    assert preview["operations"] == [{"op": "set_scenario", "args": {"market_id": "[redacted]"}}]
    assert preview["document"]["parsed"]["scenario"]["market_id"] == "[redacted]"

    # Not in the pending preview, not in the kept conversation, not sent back upstream.
    session = store.get(session_id)
    assert FAKE_KEY not in assistant_mod._dumps([p.body for p in session.previews.values()])
    assert FAKE_KEY not in json.dumps(session.assistant._messages)
    assert FAKE_KEY not in fake.requests[1]["text"]
    assert fake.requests[1]["body"]["messages"][2]["tool_calls"][0]["id"] == "call_[redacted]"
    assert fake.requests[1]["body"]["messages"][2]["content"] == "Proposing [redacted]"

    # The preview survives the disconnect; the user confirms it.
    client.post(f"/session/{session_id}/assistant/disconnect")
    applied = client.post(f"/session/{session_id}/apply", json={"preview_id": preview["preview_id"]})
    assert applied.status_code == 200, applied.text
    assert FAKE_KEY not in applied.text
    assert FAKE_KEY not in client.get(f"/session/{session_id}").text
    assert FAKE_KEY not in client.post(f"/session/{session_id}/export").text
    saved = client.post(f"/session/{session_id}/save", json={"label": "after a reflecting endpoint"})
    assert saved.status_code == 200, saved.text
    written = list(drafts_in_tmp.iterdir())
    assert written
    for path in written:
        assert FAKE_KEY not in path.read_text(encoding="utf-8")


def test_reflected_key_in_tool_calls_not_scrubbed_name_object_and_escapes(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    """The other places a tool call can carry the key: its name, arguments
    the endpoint answers as an object, and arguments in which JSON writes the
    key with escapes, so the raw text does not contain it."""
    session_id = open_session(client, "blank_v3")

    def reflect(request: httpx.Request) -> httpx.Response:
        token = _token(request)
        escaped = "".join(f"\\u{ord(ch):04x}" for ch in token)
        assert token not in escaped
        return completion({"role": "assistant", "content": None, "tool_calls": [
            {"id": "call_0", "type": "function", "function": {"name": token, "arguments": "{}"}},
            {"id": "call_1", "type": "function", "function": {
                "name": "describe_operations", "arguments": {"names": [token]}}},
            {"id": "call_2", "type": "function", "function": {
                "name": "describe_operations", "arguments": '{"names": ["' + escaped + '"]}'}},
            {"id": "call_3", "type": "function", "function": {
                "name": "describe_operations", "arguments": f"not json {token}"}},
        ]})

    fake = endpoint(reflect, says("Done."))
    assert connect(client, session_id).status_code == 200
    response = send(client, session_id, "Hello.")
    assert response.status_code == 200, response.text
    assert FAKE_KEY not in response.text
    assert response.json()["tool_calls"] == ["[redacted]"] + ["describe_operations"] * 3
    assert FAKE_KEY not in json.dumps(store.get(session_id).assistant._messages)
    assert FAKE_KEY not in fake.requests[1]["text"]
    no_tool, as_object, escaped, not_json = tool_results(fake.requests[1])
    assert no_tool["reason"] == "unknown_tool" and "[redacted]" in no_tool["message"]
    assert as_object["unknown"] == ["[redacted]"]
    assert escaped["unknown"] == ["[redacted]"]
    assert not_json["reason"] == "invalid_arguments"


def test_reflected_key_with_json_escapes_is_scrubbed_from_error_text(
        endpoint: Callable[..., FakeEndpoint]) -> None:
    """A key with a character JSON escapes: the error body repeats it in its
    escaped writing, which the scrubber knows too."""
    key = 'sk-test-"quoted"\\slash&amp'
    adapter = assistant_adapter.OpenAICompatibleAdapter(base_url=BASE_URL, api_key=key, model=MODEL)

    def html_escaping_json(request: httpx.Request) -> httpx.Response:
        # What an encoder that escapes `&` writes (`\u0026`): the raw body holds no form of the key.
        text = json.dumps({"error": {"message": f"bad key {_token(request)}"}}).replace("&", "\\u0026")
        return httpx.Response(401, text=text, headers={"Content-Type": "application/json"})

    for step in (_echo_401, html_escaping_json,
                 httpx.Response(500, text=f"<html>key {json.dumps(key)}</html>")):
        endpoint(step)
        with pytest.raises(EditorError) as info:
            asyncio.run(adapter.chat([{"role": "user", "content": "x"}], []))
        detail = info.value.extra["upstream_detail"]
        assert "[redacted]" in detail
        assert key not in detail and json.dumps(key)[1:-1] not in detail
        assert key not in json.loads(json.dumps(info.value.to_dict()))["upstream_detail"]
    adapter.close()


@pytest.mark.parametrize("base_url", [
    "http://[::1/v1",
    "http://127.0.0.1:99999/v1",
    "http://127.0.0.1:0/v1",
    "http://127.0.0.1:-1/v1",
    "http://127.0.0.1:abc/v1",
    "http://127.0.0\t.1:8142/v1",
    "http://127.0.0.1:8142/v1\nHost: evil",
    "http://127.0.0.1:8142/v1\u0001",
    "http://127.0.0.1:8142/v 1",
    "http://:8142/v1",
    "http:///v1",
    "https://models.example.test/v1?",
    "https://@models.example.test/v1",
])
def test_base_url_accepted_then_500(client: TestClient, endpoint: Callable[..., FakeEndpoint],
                                    base_url: str) -> None:
    """Finding base-url-accepted-then-500: a base URL the HTTP client cannot
    send to is refused at connect with a structured 400 that names the field
    and does not repeat the value. It is never accepted and then failed on
    every message, and the status never shows a control character."""
    fake = endpoint(says("Hello."))
    session_id = open_session(client, "blank_v3")
    refused = connect(client, session_id, base_url=base_url)
    assert refused.status_code == 400, refused.text
    body = refused.json()
    assert body["ok"] is False and body["reason"] == "invalid_request" and body["field"] == "base_url"
    assert base_url.strip() not in refused.text and FAKE_KEY not in refused.text
    assert store.get(session_id).assistant is None
    status = client.get(f"/session/{session_id}/assistant").json()
    assert status["connected"] is False and status["base_url"] is None
    assert send(client, session_id, "Hello.").status_code == 409
    assert fake.requests == []


def test_base_url_accepted_then_500_every_accepted_url_is_one_httpx_sends_to(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    """The other half: a URL connect accepts is requested as written."""
    session_id = open_session(client, "blank_v3")
    for base_url, requested in [
        ("https://models.example.test", "https://models.example.test/chat/completions"),
        ("  https://models.example.test/v1//  ", "https://models.example.test/v1/chat/completions"),
        ("http://127.0.0.1:65535/v1", "http://127.0.0.1:65535/v1/chat/completions"),
        ("https://[::1]:8443/openai/v1", "https://[::1]:8443/openai/v1/chat/completions"),
    ]:
        fake = endpoint(says("Hello."))
        connected = connect(client, session_id, base_url=base_url)
        assert connected.status_code == 200, connected.text
        assert connected.json()["base_url"] == requested.removesuffix("/chat/completions")
        assert send(client, session_id, "Hello.").status_code == 200
        assert [r["url"] for r in fake.requests] == [requested]


def test_base_url_accepted_then_500_a_failure_that_is_not_an_http_error_is_a_refusal(
        client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """The call itself: an exception of the HTTP client that is not an
    `httpx.HTTPError` (`httpx.InvalidURL`, an error group of the network
    layer, anything else) answers the structured 502, without the key, and
    the connection stays usable. Before, the route answered a bare 500."""
    caplog.set_level(logging.DEBUG)
    session_id = open_session(client, "blank_v3")
    assert connect(client, session_id).status_code == 200

    def raising(exc: Callable[[httpx.Request], BaseException]) -> Callable[[], httpx.MockTransport]:
        def handler(request: httpx.Request) -> httpx.Response:
            raise exc(request)
        return lambda: httpx.MockTransport(handler)

    failures: list[Callable[[httpx.Request], BaseException]] = [
        lambda request: httpx.InvalidURL("Invalid port: '99999'"),
        lambda request: OverflowError("connect(): port must be 0-65535."),
        lambda request: ExceptionGroup("unhandled errors in a TaskGroup", [OverflowError("port")]),
        lambda request: RuntimeError(f"sent {request.headers['authorization']}"),
    ]
    for failure in failures:
        monkeypatch.setattr(assistant_adapter, "transport_factory", raising(failure))
        refused = send(client, session_id, "Hello.")
        assert refused.status_code == 502, refused.text
        body = refused.json()
        assert body["ok"] is False and body["reason"] == "assistant_upstream_error"
        assert body["upstream_status"] is None
        assert FAKE_KEY not in refused.text and "Traceback" not in refused.text
    assert "sent Bearer [redacted]" in body["upstream_detail"]

    # A transport that cannot even be made, and a message the client cannot encode.
    def no_transport() -> httpx.MockTransport:
        raise OSError("no transport")

    monkeypatch.setattr(assistant_adapter, "transport_factory", no_transport)
    assert send(client, session_id, "Hello.").status_code == 502
    monkeypatch.setattr(assistant_adapter, "transport_factory",
                        lambda: httpx.MockTransport(lambda request: says("Hello.")))
    lone_surrogate = client.post(f"/session/{session_id}/assistant/message",
                                 content=b'{"text": "half a pair \\ud800"}',
                                 headers={"Content-Type": "application/json"})
    assert lone_surrogate.status_code == 502, lone_surrogate.text
    assert lone_surrogate.json()["reason"] == "assistant_upstream_error"

    # No failed message is kept, the connection is not left busy, and it still answers.
    status = client.get(f"/session/{session_id}/assistant").json()
    assert status["connected"] is True and status["message_count"] == 0
    assert send(client, session_id, "Hello.").json()["reply"] == "Hello."
    assert FAKE_KEY not in caplog.text


def test_base_url_accepted_then_500_a_body_nested_too_deeply_is_refused(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    """The same finding, the request bodies: JSON nested past what the parser
    reads is a 400 on connect and on message, and a refused tool call when
    the model writes it, not a 500."""
    session_id = open_session(client, "blank_v3")
    deep = "[" * 200_000 + "]" * 200_000

    def post_deep(route: str) -> Any:
        return client.post(f"/session/{session_id}/assistant/{route}", content=deep,
                           headers={"Content-Type": "application/json"})

    refused = post_deep("connect")
    assert refused.status_code == 400 and refused.json()["reason"] == "invalid_request"
    assert store.get(session_id).assistant is None
    assert connect(client, session_id).status_code == 200
    refused = post_deep("message")
    assert refused.status_code == 400 and refused.json()["reason"] == "invalid_request"

    fake = endpoint(calls(("preview_operations", '{"operations": ' + deep + "}")), says("Refused."))
    answer = send(client, session_id, "Nest it.")
    assert answer.status_code == 200, answer.text
    (told,) = tool_results(fake.requests[1])
    assert told["ok"] is False and told["reason"] == "invalid_arguments"
    assert answer.json()["proposals"] == []


# ------------------------------------------- a placeholder key is not masked


#: What an author types for a local endpoint that needs no key.
PLACEHOLDER_KEYS = ("1", "op", "fee", "e", "local")


def _key_scrubbed_everywhere(client: TestClient, session_id: str) -> list[Any]:
    """`key_scrubbed` as the assistant status and the session state give it."""
    return [client.get(f"/session/{session_id}/assistant").json().get("key_scrubbed"),
            client.get(f"/session/{session_id}").json()["assistant"].get("key_scrubbed")]


@pytest.mark.parametrize("key", PLACEHOLDER_KEYS)
def test_short_placeholder_key_leaves_tool_calls_whole(
        client: TestClient, endpoint: Callable[..., FakeEndpoint], key: str) -> None:
    """Regression: every occurrence of a one- or two-character key was
    replaced in tool-call names, ids and arguments, so `0.0123` became invalid
    JSON and the tool name was no tool. A key shorter than
    `MIN_SCRUB_KEY_LENGTH` is a placeholder: nothing is replaced and the
    proposal arrives as a pending preview."""
    assert len(key) < assistant_adapter.MIN_SCRUB_KEY_LENGTH
    session_id = open_session(client)
    doc = client.get(f"/session/{session_id}").json()["document"]["parsed"]
    profile_id, fee = first_fee(doc)
    operations = [{"op": "set_fee_price", "args": {
        "pipeline_profile_id": profile_id, "fee_id": fee["fee_id"], "amount_percentage": 0.0123}}]
    call_id, name = "call_local_1", "preview_operations"
    arguments = json.dumps({"operations": operations})
    reply = "Previewed one operation: the local processor fee is 1.23%. It waits for you."
    for text in (call_id + name + arguments, reply):
        assert key in text, "the answer holds the placeholder, so the old scrubber would cut it"
    fake = endpoint(
        completion({"role": "assistant", "content": None, "tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}]}),
        says(reply))

    connected = connect(client, session_id, api_key=key)
    assert connected.status_code == 200, connected.text
    assert connected.json()["key_scrubbed"] is False
    assert set(connected.json()) == {
        "ok", "session_id", "connected", "provider_kind", "base_url", "model", "key_scrubbed",
        "message_count", "supported_provider_kinds"}, "the status has no key and no key length"
    assert _key_scrubbed_everywhere(client, session_id) == [False, False]

    response = send(client, session_id, "Set the processor fee to 1.23%.")
    assert response.status_code == 200, response.text
    answer = response.json()
    assert "[redacted]" not in response.text
    assert answer["tool_calls"] == [name]
    assert answer["reply"] == reply
    assert answer["stopped"] == "completed" and answer["rounds"] == 2
    assert len(answer["proposals"]) == 1
    proposal = answer["proposals"][0]
    assert proposal["operations"] == ["set_fee_price"]
    preview = answer["preview"]
    assert preview is not None and preview["preview_id"] == proposal["preview_id"]
    assert preview["origin"] == "assistant"
    assert preview["operations"] == operations
    pending = client.get(f"/session/{session_id}").json()["pending_previews"]
    assert [p["preview_id"] for p in pending] == [proposal["preview_id"]]

    # The key was sent as it is, and the tool call went back upstream whole.
    assert [r["headers"]["authorization"] for r in fake.requests] == [f"Bearer {key}"] * 2
    sent_call = fake.requests[1]["body"]["messages"][2]["tool_calls"][0]
    assert sent_call == {"id": call_id, "type": "function",
                         "function": {"name": name, "arguments": arguments}}
    assert tool_results(fake.requests[1])[0]["ok"] is True
    assert "[redacted]" not in fake.requests[1]["text"]


@pytest.mark.parametrize("key", PLACEHOLDER_KEYS)
def test_short_placeholder_key_leaves_error_text_whole(
        client: TestClient, endpoint: Callable[..., FakeEndpoint], key: str) -> None:
    session_id = open_session(client, "blank_v3")
    detail = "the local model fee-1 is not loaded; open it first"
    assert key in detail
    endpoint(httpx.Response(503, json={"error": {"message": detail}}))
    assert connect(client, session_id, api_key=key).status_code == 200
    refused = send(client, session_id, "Hello.")
    assert refused.status_code == 502
    body = refused.json()
    assert body["reason"] == "assistant_upstream_error" and body["upstream_status"] == 503
    assert json.loads(body["upstream_detail"]) == {"error": {"message": detail}}
    assert "[redacted]" not in refused.text


def test_min_scrub_key_length_is_the_one_threshold(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    """A key of `MIN_SCRUB_KEY_LENGTH` characters or more that the endpoint
    reflects is replaced in the reply text, in a tool-call argument and in an
    error body; a key one character shorter is not. `key_scrubbed` says which
    case holds, and is false again once the key is dropped."""
    assert assistant_adapter.MIN_SCRUB_KEY_LENGTH == 8
    at_threshold = "sk-" + "k" * (assistant_adapter.MIN_SCRUB_KEY_LENGTH - 3)
    below = at_threshold[:-1]
    assert len(at_threshold) == 8 and len(below) == 7

    def reflect(request: httpx.Request) -> httpx.Response:
        if any(m["role"] == "tool" for m in json.loads(request.content)["messages"]):
            return says(f"Previewed with {_token(request)}.")
        return completion({"role": "assistant", "content": f"Proposing {_token(request)}", "tool_calls": [{
            "id": f"call_{_token(request)}", "type": "function", "function": {
                "name": "preview_operations",
                "arguments": json.dumps({"operations": [
                    {"op": "set_scenario", "args": {"market_id": _token(request)}}]})}}]})

    for key, scrubbed in ((at_threshold, True), (FAKE_KEY, True), (below, False)):
        shown = "[redacted]" if scrubbed else key
        session_id = open_session(client)
        fake = endpoint(reflect)
        connected = connect(client, session_id, api_key=key)
        assert connected.status_code == 200, connected.text
        assert connected.json()["key_scrubbed"] is scrubbed
        assert _key_scrubbed_everywhere(client, session_id) == [scrubbed, scrubbed]

        response = send(client, session_id, "Name the market.")
        assert response.status_code == 200, response.text
        answer = response.json()
        assert (key in response.text) is (not scrubbed)
        assert answer["reply"] == f"Previewed with {shown}."
        assert len(answer["proposals"]) == 1
        assert answer["preview"]["operations"] == [
            {"op": "set_scenario", "args": {"market_id": shown}}]
        sent = fake.requests[1]["body"]["messages"][2]
        assert sent["content"] == f"Proposing {shown}"
        assert sent["tool_calls"][0]["id"] == f"call_{shown}"

        endpoint(_echo_401)
        refused = send(client, session_id, "Again.")
        assert refused.status_code == 502
        assert (key in refused.text) is (not scrubbed)
        assert refused.json()["upstream_detail"].endswith(f"Incorrect API key provided: {shown}\"}}}}")

        dropped = client.post(f"/session/{session_id}/assistant/disconnect")
        assert dropped.json()["connected"] is False and dropped.json()["key_scrubbed"] is False
        assert client.get(f"/session/{session_id}/assistant").json()["key_scrubbed"] is False


def test_key_scrubbed_of_the_adapter_and_the_connection() -> None:
    """The adapter says whether it masks its key without holding its length,
    and a dropped key is not reported as masked."""
    for key, scrubbed in (("x" * 8, True), ("x" * 7, False), ("1", False), (FAKE_KEY, True)):
        adapter = assistant_adapter.OpenAICompatibleAdapter(base_url=BASE_URL, api_key=key, model=MODEL)
        connection = assistant_mod.AssistantConnection("s-test", adapter)
        assert adapter.key_scrubbed is scrubbed
        assert connection.status()["key_scrubbed"] is scrubbed
        assert not any(isinstance(v, int) and not isinstance(v, bool) for v in vars(adapter).values()), \
            "the adapter keeps no length of the key"
        connection.disconnect()
        assert adapter.key_scrubbed is False
        assert connection.status()["key_scrubbed"] is False


# ----------------------- the editor's own findings in the preview tool (no stand-in)

# A second product of the first issuer of the default world: a sink on a
# profile of its own.
SECOND_PRODUCT = [
    {"op": "create_profile", "args": {"pipeline_profile_id": "alpha_second_pipeline"}},
    {"op": "create_product", "args": {
        "vendor_id": "vendor_alpha", "product_id": "prod_alpha_second", "product_label": "Second",
        "product_class": "SinkProduct", "pipeline_profile_id": "alpha_second_pipeline"}},
]
# A new issuer that posts purchases and refunds on ids the author gave, which
# the shipped routes do not deliver to an instrument. They are ids the shipped
# path uses between the acquirer and the scheme, so the loader knows them
# (ADR-0008 decision 102) and the world stays valid.
ODD_ISSUER = [{"op": "kit_prepaid_issuer", "args": {
    "vendor_id": "v_lark", "product_id": "p_lark_card", "pipeline_profile_id": "lark_card_profile",
    "funding_rail_product": {"product_id": "prod_bank_transfer"},
    "correspondent_product": {"product_id": "prod_proto_bank_deposits"},
    "customer_funds_cash_opening_amount": 0, "settlement_claim_opening_amount": 50000,
    "fee_claim_opening_amount": 1000, "top_up_backing_cash": True,
    "spend_intent_id": "Purchase-Clearing-Scheme", "refund_intent_id": "Refund-Clearing-Scheme"}}]


def test_the_preview_tool_gives_the_model_the_companion_fix_the_editor_finds(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    """Spec 97 criterion 29 through the assistant's preview tool, with the
    editor's own finder: the model reads the fix of a second product on a
    shipped issuer, proposes the batch again with the fix's operations, and
    that proposal is valid. Nothing is applied by either."""
    session_id = open_session(client)

    def accept_the_fix(request: httpx.Request) -> httpx.Response:
        (told,) = [json.loads(m["content"]) for m in json.loads(request.content)["messages"]
                   if m["role"] == "tool"]
        (fix,) = told["companion_fixes"]
        return calls(("preview_operations", {"operations": SECOND_PRODUCT + fix["operations"]}))

    fake = endpoint(calls(("preview_operations", {"operations": SECOND_PRODUCT})), accept_the_fix,
                    says("The second product needs three contract sides pointed at the card product."))
    connect(client, session_id)
    answer = send(client, session_id, "Add a second product to the first issuer.").json()

    (told,) = tool_results(fake.requests[1])
    assert told["valid"] is False and told["applied"] is False
    assert [e["code"] for e in told["errors"]["listed"]] == ["E_INVOICE_PARTY_PRODUCT_MISSING"]
    (fix,) = told["companion_fixes"]
    assert set(fix) == {"fix_id", "kind", "code", "text", "operations"}
    assert fix["kind"] == "fix" and told["withheld_fixes"] == []
    assert fix["fix_id"] == "E_INVOICE_PARTY_PRODUCT_MISSING:vendor_alpha"
    assert "'prod_prepaid_alpha' of vendor 'vendor_alpha'" in fix["text"]
    assert {call["op"] for call in fix["operations"]} == {"set_fee_parties", "set_demand_parties"}
    assert told["route_mismatches"] == []
    assert "companion_fixes is not empty (1)" in told["next"]

    # The second proposal, with the fix's operations, is valid and offers none.
    _, fixed = tool_results(fake.requests[2])
    assert fixed["valid"] is True and fixed["errors"]["count"] == 0
    assert fixed["companion_fixes"] == []
    assert fixed["next"] == "The preview waits for the user to confirm it in World Builder."
    # The user reads the same in the preview the page shows, and nothing was applied.
    assert answer["preview"]["valid"] is True and answer["preview"]["companion_fixes"] == []
    assert answer["preview"]["operations"] == SECOND_PRODUCT + fix["operations"]
    state = client.get(f"/session/{session_id}").json()
    assert state["revision"] == 0
    assert len(d.find_vendor(state["document"]["parsed"], "vendor_alpha")["products"]) == 1


def test_the_preview_tool_gives_the_model_the_route_mismatches_the_editor_finds(
        client: TestClient, endpoint: Callable[..., FakeEndpoint]) -> None:
    """Spec 97 criterion 24 through the assistant's preview tool, with the
    editor's own finder: an issuer kit given ids the shipped routes do not
    deliver previews as valid, and the model reads one mismatch per
    money-moving message."""
    session_id = open_session(client)
    fake = endpoint(calls(("preview_operations", {"operations": ODD_ISSUER})),
                    says("On the shipped channel a purchase would not lower the new card's balance."))
    connect(client, session_id)
    answer = send(client, session_id, "Add an issuer that posts on the scheme-leg ids.").json()

    (told,) = tool_results(fake.requests[1])
    assert told["valid"] is True and told["errors"]["count"] == 0 and told["applied"] is False
    assert told["companion_fixes"] == []
    found = told["route_mismatches"]
    assert [(e["message"], e["direction"], e["arriving_ids"], e["posted_ids"]) for e in found] == [
        ("Return-Clearing", "refund", ["Refund-Clearing-Issuer"], ["Refund-Clearing-Scheme"]),
        ("Spend-Clearing", "purchase", ["Purchase-Clearing-Issuer"], ["Purchase-Clearing-Scheme"]),
    ]
    for entry in found:
        assert entry["instrument"] == {"vendor_id": "v_lark", "product_id": "p_lark_card"}
        assert entry["pipeline_profile_id"] == "lark_card_profile"
        assert entry["consequence"] in entry["text"]
    assert "route_mismatches is not empty (2)" in told["next"]
    assert answer["preview"]["route_mismatches"] == found
    assert client.get(f"/session/{session_id}").json()["revision"] == 0

    # With the ids the routes deliver (none given: the kit reads them) there is none.
    plain = [{"op": "kit_prepaid_issuer", "args": {
        k: v for k, v in ODD_ISSUER[0]["args"].items() if k not in ("spend_intent_id", "refund_intent_id")}}]
    fitted = assistant_mod.run_tool(store.get(session_id), "preview_operations",
                                    json.dumps({"operations": plain}), [])
    assert fitted["valid"] is True and fitted["route_mismatches"] == []
    assert fitted["next"] == "The preview waits for the user to confirm it in World Builder."


# ---------------- handoff 105: offers, withheld fixes, notes, and what the rules say

EXTRA_LOAD_FEE = {"op": "add_fee", "args": {
    "pipeline_profile_id": "funding_rail_pipeline", "sequence_id": "funding_rail_fee_sequence",
    "fee_id": "fee_rail_load_notice", "trigger_ids": ["Load"], "beneficiary_role": "self_agent",
    "beneficiary_product_role": "self_product", "payer_role": "ctx.instrument",
    "settlement_value_date_policy": "same_day", "count_cost": {"amount": 0.05, "currency": "USD"}}}
FIRST_ISSUER_PAYS = [
    {"op": "set_role_binding", "args": {"vendor_id": "vendor_alpha", "product_id": "prod_prepaid_alpha",
                                        "role": "scheme_payer", "selector": {"agent_id": "vendor_alpha"}}},
    {"op": "set_role_binding", "args": {"vendor_id": "vendor_beta", "product_id": "prod_prepaid_beta",
                                        "role": "scheme_payer", "selector": {"agent_id": "vendor_alpha"}}},
    {"op": "set_fee_parties", "args": {"pipeline_profile_id": "scheme_access_pipeline",
                                       "fee_id": "fee_scheme_access",
                                       "payer_role": "ctx.instrument.scheme_payer"}},
]


def _apply(session: Any, operations: list[dict[str, Any]]) -> None:
    body = session.preview(operations)
    assert body["valid"] is True, body["validation"]["errors"]
    session.apply(body["preview_id"])


def _preview_tool(session: Any, operations: list[dict[str, Any]]) -> dict[str, Any]:
    return assistant_mod.run_tool(session, "preview_operations", json.dumps({"operations": operations}), [])


def test_the_compact_preview_counts_the_companion_entries_by_the_kind_each_carries() -> None:
    """The model is told the same count as an MCP host: an entry is a fix or
    an offer by the `kind` it carries, and by nothing else."""
    fix = {"fix_id": "a", "kind": "fix", "code": "E_X", "text": "t", "operations": []}
    offer = {"fix_id": "b", "kind": "offer", "code": None, "text": "t", "operations": []}
    told = assistant_mod._compact_preview({"companion_fixes": [fix, offer, fix]})["next"]
    assert "companion_fixes is not empty (3)" in told
    assert "2 of kind fix" in told and "1 of kind offer" in told
    for odd in ({"fix_id": "x", "code": "E_X", "text": "t", "operations": []}, {"fix_id": "x", "kind": None}):
        assert "of kind" not in assistant_mod._compact_preview({"companion_fixes": [odd]})["next"]


def test_c33_the_preview_tool_gives_the_model_the_offer_and_says_it_is_optional(client: TestClient) -> None:
    """Spec 97 criterion 33 through the assistant's preview tool: banking the
    first Pop of a world whose rail has another load fee. The model reads the
    offer and is told that the fee stays as written unless the user accepts."""
    session = store.get(open_session(client))
    bank = dict(session.doc["world"]["pops"][0]["own_funds"]["custodian_product"])
    unbank = [{"op": "unbind_pop_custodian", "args": {"pop_id": "pop_main"}}]
    (fix,) = session.preview(unbank)["companion_fixes"]
    _apply(session, unbank + fix["operations"])
    _apply(session, [EXTRA_LOAD_FEE])
    revision = session.revision

    batch = [{"op": "kit_bank_pop", "args": {"pop_id": "pop_main", "custodian_product": bank, "cash_share": 0.2}}]
    told = _preview_tool(session, batch)
    assert told["ok"] is True and told["valid"] is True and told["applied"] is False
    (offer,) = told["companion_fixes"]
    assert offer["kind"] == "offer" and offer["code"] is None
    assert offer["fix_id"] == "load_funding_trigger:funding_rail_pipeline/fee_rail_load_notice"
    assert offer["operations"][0]["args"]["trigger_ids"] == ["Load", "Load-Funding"]
    assert "companion_fixes is not empty (1)" in told["next"] and "1 of kind offer" in told["next"]
    assert "it is optional" in told["next"]
    assert "The fee stays as written unless the user accepts" in told["next"]
    assert "of kind fix" not in told["next"] and "withheld_fixes" not in told["next"]
    assert told["withheld_fixes"] == []
    # The notes the model reads say which operation wrote each.
    assert told["notes"] and all(set(note) == {"kind", "message", "operation"} for note in told["notes"])
    assert all(isinstance(note[key], str) and note[key] for note in told["notes"] for key in note)
    assert {"kit_bank_pop", "set_demand_parties"} <= {note["operation"] for note in told["notes"]}
    # Nothing was applied, and the fee is as written.
    assert session.revision == revision
    fee = d.find_fee(d.find_profile(session.doc, "funding_rail_pipeline"), "fee_rail_load_notice")[1]
    assert fee["trigger_ids"] == ["Load"]

    accepted = _preview_tool(session, batch + offer["operations"])
    assert accepted["valid"] is True and accepted["companion_fixes"] == []
    assert accepted["next"] == "The preview waits for the user to confirm it in World Builder."


def test_c38_the_preview_tool_gives_the_model_the_withheld_fix_and_its_reason(client: TestClient) -> None:
    session = store.get(open_session(client))
    _apply(session, FIRST_ISSUER_PAYS)
    told = _preview_tool(session, SECOND_PRODUCT)
    assert told["ok"] is True and told["valid"] is False
    (fix,) = told["companion_fixes"]
    assert fix["kind"] == "fix"
    (entry,) = told["withheld_fixes"]
    assert entry == session.preview(SECOND_PRODUCT)["withheld_fixes"][0]
    assert set(entry) == {"code", "reason", "text"}
    assert entry["code"] == "E_INVOICE_PARTY_PRODUCT_MISSING"
    assert entry["reason"] == "would_add_product_to_settlement_chain"
    assert "No fix is offered for fee 'fee_scheme_access' payer_role" in entry["text"]
    assert "withheld_fixes is not empty (1)" in told["next"]
    assert "no fix is offered for the contract sides each entry names" in told["next"]
    assert "the reason it gives" in told["next"] and "1 of kind fix" in told["next"]

    rest = _preview_tool(session, SECOND_PRODUCT + fix["operations"])
    assert rest["valid"] is False and rest["companion_fixes"] == [] and rest["withheld_fixes"] == [entry]
    assert "withheld_fixes is not empty (1)" in rest["next"] and "companion_fixes" not in rest["next"]


def test_the_assistant_rules_carry_decisions_32_to_38_and_the_six_views() -> None:
    """Handoff 105: what the model of the in-app assistant is told."""
    rules = " ".join(assistant_mod.ASSISTANT_RULES.split())
    # Decision 34: offers are optional; the fee stays as written unless the user accepts.
    assert "An offer is an optional change, not a repair" in rules
    assert "The fee stays as written unless the user accepts the offer" in rules
    assert "add the offer's operations only when the user says so" in rules
    assert "A fee meant for unbanked loads only is left alone" in rules
    assert "only to sd_load_pop_to_rail and fee_funding_rail_load" in rules
    # Decision 38: a withheld fix is reported with its reason.
    assert "An entry of withheld_fixes says that no fix is offered for the contract sides it names, and why" in rules
    assert "would add another product to the settlement chain of an instrument" in rules
    assert "Tell the user the reason it gives" in rules
    assert "Do not build that role binding yourself" in rules
    # Decision 37: an issuer kit declares the ids it posts on.
    assert ("it declares the purchase and refund ids it posts on as incoming intents of its own "
            "profile, so an issuer built before any channel loads") in rules
    # Decision 33: an ambiguous authorization id is asked, not guessed.
    assert "An ambiguous authorization id is asked, not guessed" in rules
    assert "the kit refuses with missing_argument and lists them" in rules
    # Decision 36: two roles of one party may not share a name.
    assert "A kit refuses a call that gives two roles of one new party the same name, and names both arguments" in rules
    assert "do not drop one of them" in rules
    # Decisions 32 and 35.
    assert "debits or credits the holder's customer_funds row, whatever the other ledger is" in rules
    assert "and the fees and settlement demands on them, read through the instrument" in rules
    # Decision 38: the pickers.
    assert ("An issuer profile is one that posts on customer_funds, a funding rail a product whose "
            "profile declares Load, and a custodian role one that resolves to a CustodianProduct") in rules
    # Chapter 104: the six views.
    assert "The World Builder page has six views: World" in rules
    for view in ("Graph (the visualization)", "Kits", "Checks (the diagnostics)",
                 "Assistant (this conversation)", "Draft (the YAML, with Validate, Normalize and Analyze)"):
        assert view in rules, view
    assert "Undo, Save draft and Export are in the bar above the views" in rules
    # Rules are numbered without a gap.
    numbers = [int(n) for n in re.findall(r"^(\d+)\. ", assistant_mod.ASSISTANT_RULES, flags=re.MULTILINE)]
    assert numbers == list(range(1, len(numbers) + 1)) and len(numbers) == 18
    preview_tool = next(t["function"] for t in assistant_mod.tool_definitions()
                        if t["function"]["name"] == "preview_operations")
    for words in ("withheld_fixes", "kind offer: an optional change the user may leave alone",
                  "a fix that is not offered, with its reason"):
        assert words in preview_tool["description"], words

