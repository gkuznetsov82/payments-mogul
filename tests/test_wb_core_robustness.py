"""World Builder editor core: robustness of the session, the registry checks,
the drafts and the REST bodies (review of handoff 98; spec 97 §Document model,
§Session API, §Editor UI; spec 74 §UX failure behavior).

One test or a small group per review finding, named after the finding. The
ids a test uses are read from the document it opens, or are the test's own.
"""

from __future__ import annotations

import copy
import datetime
import json
from pathlib import Path
from typing import Any, Iterator

import pytest
import yaml
from fastapi.testclient import TestClient

from engine.world_builder.editor import api as editor_api
from engine.world_builder.editor import diagnostic_targets
from engine.world_builder.editor import drafts as drafts_store
from engine.world_builder.editor import inspect as inspect_mod
from engine.world_builder.editor import registry
from engine.world_builder.editor.errors import EditorError, OperationError
from engine.world_builder.editor.session import SessionStore, store
from engine.world_builder.editor.templates import template_yaml
from engine.world_builder.service import app

BLANK = "blank_v3"
FIXTURE = "v3_pipeline_full"
JSON_HEADERS = {"content-type": "application/json"}


# ------------------------------------------------------------------ fixtures


@pytest.fixture(autouse=True)
def drafts_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Nothing is written outside pytest's tmp_path."""
    directory = tmp_path / "drafts"
    monkeypatch.setenv(drafts_store.DRAFTS_DIR_ENV, str(directory))
    return directory


@pytest.fixture(autouse=True)
def close_sessions() -> Iterator[None]:
    """Close what the test opened in the process-wide store."""
    before = {s.session_id for s in store.sessions()}
    yield
    for session in store.sessions():
        if session.session_id not in before:
            store.close(session.session_id, on_dirty="discard")


@pytest.fixture()
def client() -> TestClient:
    # A failure the service does not foresee must still be an HTTP answer here.
    return TestClient(app, raise_server_exceptions=False)


# ------------------------------------------------------------------- helpers


def op(name: str, **args: Any) -> dict[str, Any]:
    return {"op": name, "args": args}


def open_ok(client: TestClient, **source: Any) -> dict[str, Any]:
    response = client.post("/session/open", json=source)
    assert response.status_code == 200, response.text
    state = response.json()
    assert state["ok"] is True and state["session_id"]
    return state


def raw_preview(client: TestClient, session_id: str, raw_body: str) -> Any:
    """A preview whose body is written by hand, so it can hold the tokens a
    JSON library never emits (NaN, Infinity, a number that overflows)."""
    return client.post(f"/session/{session_id}/preview", content=raw_body, headers=JSON_HEADERS)


def refused(response: Any, reason: str) -> dict[str, Any]:
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["ok"] is False and body["reason"] == "operation_refused"
    assert body["refusal"]["reason"] == reason, body
    assert "preview_id" not in body
    return body["refusal"]


def get_state(client: TestClient, session_id: str) -> dict[str, Any]:
    response = client.get(f"/session/{session_id}")
    assert response.status_code == 200, response.text
    return response.json()


def fixture_doc() -> dict[str, Any]:
    return yaml.safe_load(template_yaml(FIXTURE))


def dump(doc: dict[str, Any]) -> str:
    return yaml.safe_dump(doc, sort_keys=False)


def spec_of(params: dict[str, dict[str, Any]]) -> registry.OperationSpec:
    """An operation declaration of this file's own, never registered."""
    return registry.OperationSpec(
        name="robustness_probe", group="document", summary="", params=params, required=(),
        companions=(), codes=(), handler=lambda ctx, args: None)


def pane_paths(payload: dict[str, Any]) -> list[str]:
    """Every field path an entity pane shows."""
    paths: list[str] = []
    for section in payload["sections"]:
        paths += [f["path"] for f in section["fields"]]
        for row in section.get("rows") or []:
            paths += [f["path"] for f in row["fields"]]
    return paths


def names_a_field(field_path: str, paths: list[str]) -> bool:
    """The match the UI makes: the same path, a field inside the named
    location, or the field that holds it."""
    def is_prefix(prefix: str, path: str) -> bool:
        return path == prefix or (path.startswith(prefix) and path[len(prefix)] in ".[")
    return any(is_prefix(field_path, p) or is_prefix(p, field_path) for p in paths)


# ============================================== non-finite-number-arguments


NON_FINITE_BODIES = (
    '{"operations":[{"op":"update_pop","args":{"pop_id":"%s","daily_onboard":1e400}}]}',
    '{"operations":[{"op":"update_pop","args":{"pop_id":"%s","daily_onboard":NaN}}]}',
    '{"operations":[{"op":"update_pop","args":{"pop_id":"%s","daily_transact_amount":-Infinity}}]}',
    '{"operations":[{"op":"update_pop","args":{"pop_id":"%s","daily_transact_amount":'
    '{"amount":Infinity,"currency":"USD"}}}]}',
)


@pytest.mark.parametrize("raw_body", NON_FINITE_BODIES)
def test_non_finite_number_arguments_are_refused_over_rest(client: TestClient, raw_body: str) -> None:
    state = open_ok(client, template=FIXTURE)
    session_id = state["session_id"]
    pop_id = state["document"]["parsed"]["world"]["pops"][0]["pop_id"]
    refusal = refused(raw_preview(client, session_id, raw_body % pop_id), "invalid_argument")
    assert "finite" in refusal["message"]
    after = get_state(client, session_id)
    assert after["pending_previews"] == [] and after["revision"] == 0 and after["dirty"] is False


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_number_arguments_are_refused_wherever_they_sit(value: float) -> None:
    spec = spec_of({
        "rate": registry.NUMBER,
        "amount": registry.MONEY,
        "free": registry.OBJECT,
        "rows": registry.array_of({"type": "object", "properties": {"share": registry.NUMBER}}),
    })
    for args in (
        {"rate": value},
        {"amount": value},
        {"amount": {"amount": value, "currency": "USD"}},
        {"free": {"deep": {"deeper": [1, {"x": value}]}}},
        {"rows": [{"share": 0.5}, {"share": value}]},
    ):
        with pytest.raises(OperationError) as refusal:
            registry.check_arguments(spec, args)
        assert refusal.value.reason == "invalid_argument"
        assert "finite" in refusal.value.message
    # A finite number, an integer and a boolean elsewhere are untouched.
    fine = {"rate": 0.25, "amount": {"amount": 5, "currency": "USD"}, "free": {"a": [1, 2.5, True]}}
    assert registry.check_arguments(spec, fine) == fine


# ================================================== kit-nonfinite-amount-500


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_kit_nonfinite_amount_is_refused_and_no_preview_is_stored(client: TestClient, token: str) -> None:
    session_id = open_ok(client, template=BLANK)["session_id"]
    body = ('{"operations":[{"op":"kit_custodian_bank","args":{"vendor_id":"h_bank","product_id":"h_dep",'
            '"pipeline_profile_id":"h_prof","cash_opening_amount":%s}}]}' % token)
    refusal = refused(raw_preview(client, session_id, body), "invalid_argument")
    assert refusal["operation"] == "kit_custodian_bank" and "cash_opening_amount" in refusal["message"]
    # No preview the caller never received is pending, and the session reads.
    assert get_state(client, session_id)["pending_previews"] == []


def _takes_a_number(schema: dict[str, Any]) -> bool:
    return schema.get("type") == "number" or any(
        option.get("type") == "number" for option in schema.get("anyOf", ()))


def _placeholder(schema: dict[str, Any]) -> Any:
    """Any value of the declared type; the handler is never reached."""
    if "enum" in schema:
        return schema["enum"][0]
    if "anyOf" in schema:
        return _placeholder(schema["anyOf"][0])
    kind = schema.get("type")
    kind = kind[0] if isinstance(kind, list) else kind
    return {"string": "x", "number": 1, "integer": 1, "boolean": True, "array": []}.get(kind, {})


def test_kit_nonfinite_amount_is_refused_for_every_kit_money_argument() -> None:
    """The check sits in the registry, before any handler: a kit never sees
    NaN as an opening balance, so its backing-cash check cannot be skipped."""
    doc = fixture_doc()
    checked = 0
    for spec in (s for s in registry.all_specs() if s.kit):
        required = {name: _placeholder(spec.params[name]) for name in spec.required}
        for name, schema in spec.params.items():
            if not _takes_a_number(schema):
                continue
            for value in (float("nan"), float("inf")):
                with pytest.raises(OperationError) as refusal:
                    registry.run_batch(doc, [op(spec.name, **{name: value, **{
                        k: v for k, v in required.items() if k != name}})])
                assert refusal.value.reason == "invalid_argument", (spec.name, name, refusal.value.message)
                assert f"argument '{name}'" in refusal.value.message and "finite" in refusal.value.message
                checked += 1
    assert checked >= 2


# ================================= unserializable-values-500-and-committed-apply


def test_json_safe_shows_what_json_cannot_carry() -> None:
    value = {
        "nan": float("nan"), "inf": float("inf"), "ninf": float("-inf"), "fine": 1.5,
        "bytes": b"\xff", "date": datetime.date(2026, 2, 1), "set": {"b", "a"},
        datetime.date(2026, 1, 1): "date key", 7: "int key", None: "null key", True: "bool key",
        "surrogate": "half \ud83d emoji", "tuple": (1, 2),
    }
    safe = editor_api.json_safe(value)
    assert safe["nan"] == ".nan" and safe["inf"] == ".inf" and safe["ninf"] == "-.inf"
    assert safe["fine"] == 1.5 and safe["bytes"] == "!!binary /w==" and safe["date"] == "2026-02-01"
    assert safe["set"] == ["a", "b"] and safe["tuple"] == [1, 2]
    assert safe["2026-01-01"] == "date key" and safe["7"] == "int key"
    assert safe["null"] == "null key" and safe["true"] == "bool key"
    # Strict JSON, as the REST layer writes it.
    text = json.dumps(safe, allow_nan=False, ensure_ascii=False)
    text.encode("utf-8")
    # A document far deeper than any world is cut, not a crash.
    deep: Any = "leaf"
    for _ in range(5000):
        deep = [deep]
    json.dumps(editor_api.json_safe({"a": deep}), allow_nan=False)


@pytest.mark.parametrize("line, shown", [
    ("x: .inf", ".inf"), ("x: -.inf", "-.inf"), ("x: .nan", ".nan"), ("x: !!binary /w==", "!!binary /w=="),
])
def test_unserializable_values_open_edit_save_and_reopen(client: TestClient, line: str, shown: str) -> None:
    text = f"config_version: v0\n{line}\n"
    state = open_ok(client, yaml_text=text)
    session_id = state["session_id"]
    # The text is the truth; `parsed` shows the value as text.
    assert state["document"]["yaml_text"] == text
    assert state["document"]["parsed"]["x"] == shown
    assert store.get(session_id).doc["x"] != shown  # the session still holds the real value
    assert client.get("/session/current").json()["session_id"] == session_id
    # Preview, apply, undo, redo, save and reopen all answer.
    previewed = client.post(f"/session/{session_id}/preview", json={"operations": [op("set_scenario", seed=7)]})
    assert previewed.status_code == 200, previewed.text
    assert previewed.json()["document"]["parsed"]["x"] == shown
    applied = client.post(f"/session/{session_id}/apply", json={"preview_id": previewed.json()["preview_id"]})
    assert applied.status_code == 200, applied.text
    assert applied.json()["revision"] == 1
    assert client.get(f"/session/{session_id}/summary").status_code == 200
    assert client.post(f"/session/{session_id}/undo").status_code == 200
    assert client.post(f"/session/{session_id}/redo").status_code == 200
    saved = client.post(f"/session/{session_id}/save")
    assert saved.status_code == 200, saved.text
    reopened = open_ok(client, draft_id=saved.json()["draft_id"])
    assert reopened["document"]["parsed"]["x"] == shown and reopened["undo_depth"] == 1


def test_unserializable_string_argument_is_refused(client: TestClient) -> None:
    session_id = open_ok(client, template=BLANK)["session_id"]
    body = '{"operations":[{"op":"set_scenario","args":{"market_id":"a\\ud83db"}}]}'
    refusal = refused(raw_preview(client, session_id, body), "invalid_argument")
    assert "Unicode" in refusal["message"]
    assert get_state(client, session_id)["pending_previews"] == []


def test_a_response_that_cannot_be_written_leaves_nothing_half_done(
        client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever a body may one day hold: a preview the caller never received
    is not pending, an open the caller never received is not the current
    draft, and the answer is a structured envelope."""
    session_id = open_ok(client, template=BLANK)["session_id"]
    sessions_before = {s.session_id for s in store.sessions()}

    def cannot_write(body: Any, _depth: int = 0) -> Any:
        raise ValueError("Out of range float values are not JSON compliant")

    monkeypatch.setattr(editor_api, "json_safe", cannot_write)
    failed = client.post(f"/session/{session_id}/preview", json={"operations": [op("set_scenario", seed=7)]})
    assert failed.status_code == 500
    assert failed.json() == {
        "ok": False, "reason": "internal_error",
        "message": "World Builder failed on this request (ValueError); the server log has the details"}
    opened = client.post("/session/open", json={"template": BLANK})
    assert opened.status_code == 500 and opened.json()["reason"] == "internal_error"
    monkeypatch.undo()

    assert store.get(session_id).previews == {}
    assert {s.session_id for s in store.sessions()} == sessions_before
    current = store.current_ui_session()
    assert current is None or current.session_id in sessions_before
    assert client.get("/session/current").status_code == 200


# ========================================= nan-document-crashes-session-open


def test_nan_document_opens_as_a_draft(client: TestClient) -> None:
    doc = fixture_doc()
    pop = doc["world"]["pops"][0]
    pop["daily_transact_amount"] = float("nan")
    text = dump(doc)
    assert ".nan" in text
    state = open_ok(client, yaml_text=text)
    assert state["document"]["yaml_text"] == text
    assert state["document"]["parsed"]["world"]["pops"][0]["daily_transact_amount"] == ".nan"
    # The session API says what POST /validate says.
    assert state["valid"] is client.post("/validate", json={"yaml_text": text}).json()["valid"]
    current = client.get("/session/current")
    assert current.status_code == 200 and current.json()["session_id"] == state["session_id"]


# ===================================== session-open-500-when-analysis-crashes


def _product_with(doc: dict[str, Any], **changes: Any) -> str:
    doc["world"]["vendor_agents"][0]["products"][0].update(changes)
    return dump(doc)


ANALYSIS_CRASHERS = {
    "world is a string": "config_version: v0\nworld: x\n",
    "role bindings are a string": _product_with(fixture_doc(), pipeline_role_bindings="x"),
    "product id is a mapping": _product_with(fixture_doc(), product_id={"a": 1}),
}


@pytest.mark.parametrize("name", sorted(ANALYSIS_CRASHERS))
def test_session_opens_when_analysis_crashes(client: TestClient, name: str) -> None:
    text = ANALYSIS_CRASHERS[name]
    validated = client.post("/validate", json={"yaml_text": text}).json()
    assert validated["valid"] is False
    state = open_ok(client, yaml_text=text)
    # The invalid draft is open, with the loader's diagnostics and an empty graph.
    assert state["valid"] is False and state["document"]["parses"] is True
    assert [e["code"] for e in state["validation"]["errors"]] == [e["code"] for e in validated["errors"]]
    analysis = state["analysis"]
    assert analysis["graph"] == {"nodes": [], "edges": []} and analysis["valid"] is False
    assert analysis["pipeline_views"] == [] and analysis["unresolved_refs"] == []
    assert [e["code"] for e in analysis["errors"]] == [e["code"] for e in validated["errors"]]
    assert isinstance(analysis["analysis_error"], str) and "graph could not be built" in analysis["analysis_error"]
    # It is a session like any other: listed as current, saved, closed.
    assert client.get("/session/current").json()["session_id"] == state["session_id"]
    assert client.post(f"/session/{state['session_id']}/save").status_code == 200
    # A document the analysis reads has no such note.
    assert "analysis_error" not in open_ok(client, template=FIXTURE)["analysis"]


def test_session_opens_on_a_deeply_nested_document(client: TestClient) -> None:
    text = "a: " + "[" * 3000 + "]" * 3000 + "\n"
    state = open_ok(client, yaml_text=text)
    assert state["document"]["yaml_text"] == text and state["valid"] is False
    session_id = state["session_id"]
    assert client.get(f"/session/{session_id}").status_code == 200
    # An operation cannot be applied to it; that is a refusal, not a crash.
    answer = client.post(f"/session/{session_id}/preview", json={"operations": [op("set_scenario", seed=7)]})
    assert answer.status_code == 409 and answer.json()["reason"] == "document_too_deep"
    assert get_state(client, session_id)["pending_previews"] == []


# ================================ mcp-open-session-internal-error-on-odd-yaml


def test_open_session_on_odd_yaml_opens_with_diagnostics() -> None:
    """`SessionStore.open` is what the MCP tool `open_session` calls."""
    sessions = SessionStore()
    for text in ("world: [1,2]\npipeline: 5\n", "world: 5\n"):
        session = sessions.open(yaml_text=text)
        assert session.doc is not None and session.valid is False
        assert session.validation["errors"]
        assert session.analysis["graph"] == {"nodes": [], "edges": []}
        assert "analysis_error" in session.analysis
        assert session.state()["document"]["parses"] is True

    # An integer too long for the YAML constructor: the text does not parse.
    session = sessions.open(yaml_text="a: " + "9" * 5000)
    assert session.doc is None and session.valid is False
    assert [e["code"] for e in session.validation["errors"]] == ["E_YAML_PARSE"]
    assert [e["code"] for e in session.analysis["errors"]] == ["E_YAML_PARSE"]
    assert "analysis_error" not in session.analysis
    with pytest.raises(EditorError) as refusal:
        session.preview([op("set_scenario", seed=1)])
    assert refusal.value.reason == "document_unparsed"


# ====================================== save-failure-unstructured-and-sticky


def _dirty(client: TestClient) -> str:
    session_id = open_ok(client, template=BLANK, label="kept label")["session_id"]
    previewed = client.post(f"/session/{session_id}/preview", json={"operations": [op("set_scenario", seed=7)]})
    assert client.post(f"/session/{session_id}/apply",
                       json={"preview_id": previewed.json()["preview_id"]}).status_code == 200
    return session_id


def test_save_failure_is_structured_and_names_the_directory(
        client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blocker = tmp_path / "a_regular_file"
    blocker.write_text("not a directory")
    unwritable = blocker / "drafts"
    monkeypatch.setenv(drafts_store.DRAFTS_DIR_ENV, str(unwritable))
    session_id = _dirty(client)

    for response in (
        client.post(f"/session/{session_id}/save", json={"label": "new label"}),
        client.post(f"/session/{session_id}/close", json={"on_dirty": "save", "label": "new label"}),
    ):
        assert response.status_code == 500, response.text
        body = response.json()
        assert body["ok"] is False and body["reason"] == "draft_write_failed"
        assert body["directory"] == str(unwritable) and str(unwritable) in body["message"]
    # Nothing was committed: the session is open, dirty, unsaved, and keeps its label.
    state = get_state(client, session_id)
    assert state["dirty"] is True and state["draft_id"] is None and state["label"] == "kept label"

    # The same session saves once the directory can be written.
    monkeypatch.setenv(drafts_store.DRAFTS_DIR_ENV, str(tmp_path / "drafts"))
    saved = client.post(f"/session/{session_id}/save", json={"label": "new label"})
    assert saved.status_code == 200, saved.text
    assert get_state(client, session_id)["label"] == "new label"


def test_save_failure_a_label_that_cannot_be_written_is_refused_and_not_sticky(
        client: TestClient, drafts_dir: Path) -> None:
    session_id = _dirty(client)
    bad = client.post(f"/session/{session_id}/save", content='{"label":"half \\ud83d emoji"}', headers=JSON_HEADERS)
    assert bad.status_code == 400, bad.text
    assert bad.json()["ok"] is False and bad.json()["reason"] == "invalid_text"
    # The label was not committed, so the session reads and the next save works.
    assert get_state(client, session_id)["label"] == "kept label"
    saved = client.post(f"/session/{session_id}/save")
    assert saved.status_code == 200, saved.text
    assert [p.name for p in drafts_dir.iterdir()] == [f"{saved.json()['draft_id']}.draft.json"]
    # The same holds for the label and for the text of an open.
    for body in ('{"label":"half \\ud83d emoji"}', '{"yaml_text":"a: \\"half \\ud83d emoji\\"\\n"}'):
        opened = client.post("/session/open", content=body, headers=JSON_HEADERS)
        assert opened.status_code == 400, opened.text
        assert opened.json()["reason"] == "invalid_text" and "lone surrogate" in opened.json()["message"]


def test_save_failure_leaves_no_partial_file(drafts_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def cannot_replace(self: Path, target: Any) -> None:
        raise PermissionError("read-only directory")

    monkeypatch.setattr(Path, "replace", cannot_replace)
    with pytest.raises(EditorError) as failure:
        drafts_store.write_draft(draft_id=None, label="x", yaml_text="a: 1\n", valid=False, error_codes=[])
    assert failure.value.status == 500 and failure.value.reason == "draft_write_failed"
    assert str(drafts_dir) in failure.value.message
    assert list(drafts_dir.iterdir()) == []


def test_save_failure_at_shutdown_does_not_stop_the_other_drafts(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sessions = SessionStore()
    opened = [sessions.open(template=BLANK, label=f"draft {i}") for i in range(3)]
    for session in opened:
        session.apply(session.preview([op("set_scenario", seed=7)])["preview_id"])
    write = drafts_store.write_draft
    calls: list[str] = []

    def first_one_fails(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["label"])
        if len(calls) == 1:
            raise EditorError(500, "draft_write_failed", "the disk said no")
        return write(**kwargs)

    monkeypatch.setattr(drafts_store, "write_draft", first_one_fails)
    saved = sessions.autosave_dirty()
    assert len(calls) == 3 and len(saved) == 2
    assert {entry["label"] for entry in saved} == {"draft 1 (autosave)", "draft 2 (autosave)"}
    # An autosave is a copy: the session keeps its own label and stays dirty.
    assert [s.label for s in opened] == ["draft 0", "draft 1", "draft 2"] and all(s.dirty for s in opened)

    # The service's shutdown does not raise when no draft can be written.
    monkeypatch.undo()
    blocker = tmp_path / "a_regular_file"
    blocker.write_text("not a directory")
    monkeypatch.setenv(drafts_store.DRAFTS_DIR_ENV, str(blocker / "drafts"))
    with TestClient(app) as running:
        _dirty(running)


# ======================================== draft-file-contents-not-validated


def _write_draft_file(directory: Path, name: str, content: Any) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    text = content if isinstance(content, str) else json.dumps(content)
    (directory / f"{name}.draft.json").write_text(text, encoding="utf-8")


def test_draft_file_contents_one_bad_file_does_not_hide_the_drafts(client: TestClient, drafts_dir: Path) -> None:
    good = client.post(f"/session/{open_ok(client, template=BLANK)['session_id']}/save").json()["draft_id"]
    _write_draft_file(drafts_dir, "odd_saved_at", {"draft_id": "odd_saved_at", "yaml_text": "a: 1\n",
                                                   "saved_at": 5, "label": ["x"], "error_codes": "E_X"})
    _write_draft_file(drafts_dir, "not_json", "{ this is not JSON")
    _write_draft_file(drafts_dir, "not_an_object", [1, 2])
    _write_draft_file(drafts_dir, "no_text", {"draft_id": "no_text", "yaml_text": 7})
    _write_draft_file(drafts_dir, "other_name", {"draft_id": "somethingelse", "yaml_text": "a: 1\n",
                                                 "saved_at": "2026-01-01T00:00:00+00:00"})

    listed = client.get("/drafts")
    assert listed.status_code == 200, listed.text
    by_id = {entry["draft_id"]: entry for entry in listed.json()["drafts"]}
    # The good draft is listed; a file that is not a draft is left out.
    assert set(by_id) == {good, "odd_saved_at", "other_name"}
    assert by_id["odd_saved_at"]["saved_at"] is None and by_id["odd_saved_at"]["error_codes"] == []
    assert by_id["odd_saved_at"]["label"] == "odd_saved_at"
    # Every listed id opens: the id is the file's name, not what the file says.
    for draft_id in by_id:
        assert open_ok(client, draft_id=draft_id)["draft_id"] == draft_id
    assert client.post("/session/open", json={"draft_id": "somethingelse"}).status_code == 404
    # A file that is not a draft is a refusal that names it, not a server fault.
    for name in ("not_json", "not_an_object", "no_text"):
        answer = client.post("/session/open", json={"draft_id": name})
        assert answer.status_code == 422, answer.text
        assert answer.json()["ok"] is False and answer.json()["reason"] == "draft_unreadable"


def test_draft_file_contents_malformed_history_is_dropped_and_said(client: TestClient, drafts_dir: Path) -> None:
    before = len(store.sessions())
    _write_draft_file(drafts_dir, "odd_history", {
        "draft_id": "odd_history", "yaml_text": "config_version: v0\n",
        "undo": [{"yaml_text": "a: 1\n"},                      # no label: usable
                 {"label": "no text"}, "not an entry",         # dropped
                 {"yaml_text": "a: 2\n", "label": 9}],         # dropped
        "redo": [{"yaml_text": 7, "label": None}],             # dropped
    })
    state = open_ok(client, draft_id="odd_history")
    session_id = state["session_id"]
    assert state["undo_depth"] == 1 and state["redo_depth"] == 0 and state["undo_label"] is None
    assert state["source"]["kind"] == "draft" and state["source"]["dropped_history"] == {"undo": 3, "redo": 1}
    assert "dropped" in state["source"]["note"]
    assert client.post(f"/session/{session_id}/redo").status_code == 409
    undone = client.post(f"/session/{session_id}/undo")
    assert undone.status_code == 200 and undone.json()["document"]["yaml_text"] == "a: 1\n"
    assert undone.json()["redo_depth"] == 1 and undone.json()["redo_label"] is None
    assert client.post(f"/session/{session_id}/redo").json()["document"]["yaml_text"] == "config_version: v0\n"
    assert len(store.sessions()) == before + 1

    # A draft the service wrote says nothing of the kind.
    saved = client.post(f"/session/{session_id}/save").json()["draft_id"]
    assert "dropped_history" not in open_ok(client, draft_id=saved)["source"]

    # A history that is not a list is dropped whole.
    _write_draft_file(drafts_dir, "history_is_text", {"yaml_text": "a: 1\n", "undo": "x", "redo": {"a": 1}})
    odd = open_ok(client, draft_id="history_is_text")
    assert odd["undo_depth"] == 0 and odd["redo_depth"] == 0
    assert odd["source"]["dropped_history"] == {"undo": 1, "redo": 1}


def test_draft_file_contents_undo_restores_before_the_stacks_move(monkeypatch: pytest.MonkeyPatch) -> None:
    """A restore that fails consumes nothing: the entry can be tried again."""
    from engine.world_builder.editor import session as session_mod

    session = SessionStore().open(template=BLANK)
    session.apply(session.preview([op("set_scenario", seed=7)])["preview_id"])
    evaluate = session_mod._evaluate

    def fails(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("cannot evaluate")

    for walk, stack in ((session.undo_last, "undo"), (session.redo_last, "redo")):
        text, revision = session.yaml_text, session.revision
        monkeypatch.setattr(session_mod, "_evaluate", fails)
        with pytest.raises(RuntimeError):
            walk()
        assert len(getattr(session, stack)) == 1 and session.yaml_text == text and session.revision == revision
        monkeypatch.setattr(session_mod, "_evaluate", evaluate)
        walk()
        assert len(getattr(session, stack)) == 0


# ================================================= nested-unknown-keys-written


FIXED_SHAPE = {
    "type": "object",
    "properties": {"min": registry.NUMBER, "max": registry.NUMBER},
    "required": ["min"],
    "additionalProperties": False,
}


def test_nested_unknown_keys_are_refused_where_the_schema_fixes_the_shape() -> None:
    spec = spec_of({
        "friction": FIXED_SHAPE,
        "rows": registry.array_of(FIXED_SHAPE),
        "either": {"anyOf": [registry.NUMBER, FIXED_SHAPE]},
        "outer": {"type": "object", "properties": {"inner": FIXED_SHAPE}},
        "open": {"type": "object", "properties": {"min": registry.NUMBER}},
    })
    for args, where in (
        ({"friction": {"min": 0.1, "max": 0.2, "mean": 0.15}}, "friction"),
        ({"rows": [{"min": 1}, {"min": 1, "mean": 2}]}, "[1]"),
        ({"either": {"min": 1, "mean": 2}}, "either"),
        ({"outer": {"inner": {"min": 1, "mean": 2}}}, "inner"),
    ):
        with pytest.raises(OperationError) as refusal:
            registry.check_arguments(spec, args)
        error = refusal.value
        assert error.reason == "unknown_argument", error.message
        # The reason names the key and the keys the object takes.
        assert "'mean'" in error.message and "['max', 'min']" in error.message and where in error.message
        assert error.details["unknown"] == ["mean"] and error.details["accepted"] == ["max", "min"]
        assert error.details["argument"] == next(iter(args))
    # A declared shape is accepted; a missing key is still its own refusal.
    fine = {"friction": {"min": 0.1, "max": 0.2}, "rows": [{"min": 1}], "either": 3, "outer": {"inner": {"min": 1}}}
    assert registry.check_arguments(spec, fine) == fine
    with pytest.raises(OperationError) as refusal:
        registry.check_arguments(spec, {"friction": {"max": 1}})
    assert refusal.value.reason == "invalid_argument"
    # An object that does not fix its shape keeps taking other keys.
    assert registry.check_arguments(spec, {"open": {"min": 1, "mean": 2}}) == {"open": {"min": 1, "mean": 2}}


def test_nested_unknown_keys_refusal_reaches_the_preview() -> None:
    """Through a batch the refusal names the operation, as a top-level
    unknown argument does."""
    spec = spec_of({"friction": FIXED_SHAPE})
    with pytest.raises(OperationError) as refusal:
        registry.check_arguments(spec, {"friction": {"min": 1, "mean": 2}})
    assert refusal.value.to_dict()["reason"] == "unknown_argument"
    assert refusal.value.message.startswith("robustness_probe: argument 'friction'")


# ============================ diagnostic-field-not-opened-for-schema-errors


def _error(report: dict[str, Any], code: str) -> dict[str, Any]:
    matches = [e for e in report["errors"] if e["code"] == code]
    assert matches, [e["code"] for e in report["errors"]]
    return matches[0]


def test_diagnostic_of_a_pop_schema_error_names_its_node_and_field() -> None:
    doc = fixture_doc()
    index = len(doc["world"]["pops"]) - 1
    pop_id = doc["world"]["pops"][index]["pop_id"]
    doc["world"]["pops"][index]["pop_count"] = 0
    session = SessionStore().open(yaml_text=dump(doc))

    error = _error(session.validation, "E_POP_COUNT_INVALID")
    assert error["path"] == f"world.pops.{index}.pop_count"       # the loader's path is kept
    assert error["node_id"] == f"pop:{pop_id}" and error["graph_view"] == "topology"
    assert error["field_path"] == f"world.pops[{pop_id}].pop_count"
    # The node is on the graph and its pane has that very field.
    assert error["node_id"] in {n["id"] for n in session.analysis["graph"]["nodes"]}
    assert error["field_path"] in pane_paths(inspect_mod.inspect_node(session, error["node_id"]))
    # The analysis carries the same diagnostics, with the same target.
    assert _error(session.analysis, "E_POP_COUNT_INVALID")["node_id"] == error["node_id"]
    # It is what the REST state returns.
    assert _error(session.state()["validation"], "E_POP_COUNT_INVALID")["field_path"] == error["field_path"]


def test_diagnostic_of_a_product_and_of_a_profile_rule_names_its_node_and_field() -> None:
    doc = fixture_doc()
    vi, pi = next((vi, pi) for vi, vendor in enumerate(doc["world"]["vendor_agents"])
                  for pi, product in enumerate(vendor["products"]) if "onboarding_friction" in product)
    doc["world"]["vendor_agents"][vi]["products"][pi]["onboarding_friction"] = {"min": 0.9, "max": 0.1}
    fi = next(i for i, profile in enumerate(doc["pipeline"]["pipeline_profiles"])
              if profile.get("ledger_construction"))
    profile = doc["pipeline"]["pipeline_profiles"][fi]
    profile["ledger_construction"][0]["normal_side"] = "sideways"
    session = SessionStore().open(yaml_text=dump(doc))

    friction = _error(session.validation, "E_FRICTION_RANGE_INVALID")
    assert friction["path"].startswith(f"world.vendor_agents.{vi}.products.{pi}.")
    vendor = doc["world"]["vendor_agents"][vi]
    assert friction["node_id"] == f"product:{vendor['vendor_id']}/{vendor['products'][pi]['product_id']}"
    assert friction["graph_view"] == "topology"
    assert names_a_field(friction["field_path"], pane_paths(inspect_mod.inspect_node(session, friction["node_id"])))

    ledger = _error(session.validation, "E_LEDGER_NORMAL_SIDE_INVALID")
    assert ledger["path"] == f"pipeline.pipeline_profiles.{fi}.ledger_construction.0.normal_side"
    assert ledger["graph_view"] == "pipeline"
    view = next(v for v in session.analysis["pipeline_views"] if v["profile_id"] == profile["pipeline_profile_id"])
    assert ledger["node_id"] in {n["id"] for n in view["nodes"]}
    pane = inspect_mod.inspect_node(session, ledger["node_id"])
    assert pane["kind"] == "pv_ledger" and pane["id"] == profile["ledger_construction"][0]["ledger_ref"]
    assert ledger["field_path"] in pane_paths(pane)


def test_diagnostic_targets_reach_a_preview_and_follow_the_row() -> None:
    session = SessionStore().open(template=FIXTURE)
    pops = session.doc["world"]["pops"]
    pop_id = pops[-1]["pop_id"]
    body = session.preview([op("update_pop", pop_id=pop_id, pop_count=0)])
    error = _error(body["validation"], "E_POP_COUNT_INVALID")
    assert error["node_id"] == f"pop:{pop_id}" and error["field_path"] == f"world.pops[{pop_id}].pop_count"
    applied = session.apply(body["preview_id"])
    assert _error(applied["validation"], "E_POP_COUNT_INVALID")["node_id"] == f"pop:{pop_id}"
    undone = session.undo_last()
    assert undone["valid"] is True
    assert _error(session.redo_last()["validation"], "E_POP_COUNT_INVALID")["field_path"] == error["field_path"]


def test_diagnostic_targets_never_replace_a_node_and_skip_what_names_no_row() -> None:
    doc = fixture_doc()
    pop_id = doc["world"]["pops"][0]["pop_id"]
    analysis = SessionStore().open(yaml_text=dump(doc)).analysis
    supplied = {"code": "E_X", "path": "world.pops.0.pop_count", "node_id": "edge-or-node:given",
                "graph_view": "pipeline"}
    unindexed = {"code": "E_Y", "path": "pipeline.pipeline_profiles[].posting_rules[].source_ledger_ref",
                 "node_id": None, "graph_view": "pipeline"}
    pathless = {"code": "E_Z", "path": None, "node_id": None, "graph_view": None}
    beyond = {"code": "E_W", "path": "world.pops.99.pop_count", "node_id": None, "graph_view": "topology"}
    missing = {"code": "E_V", "path": "world.pops.0.own_funds.nothing_here", "node_id": None}
    validation = {"errors": [supplied, unindexed, pathless, beyond], "warnings": [missing]}
    before = copy.deepcopy(validation)
    diagnostic_targets.enrich(validation, analysis, doc)

    # A node the diagnostic already has is kept, with its view; the field is still named.
    assert supplied["node_id"] == "edge-or-node:given" and supplied["graph_view"] == "pipeline"
    assert supplied["field_path"] == f"world.pops[{pop_id}].pop_count"
    # A path with no index, no path, and an index the document does not hold: untouched.
    assert [unindexed, pathless, beyond] == before["errors"][1:]
    # A required field that is missing is named where it goes; a warning is enriched too.
    assert missing["field_path"] == f"world.pops[{pop_id}].own_funds.nothing_here"
    assert missing["node_id"] == f"pop:{pop_id}" and missing["graph_view"] == "topology"
    # A draft that does not parse has nothing to resolve.
    untouched = {"errors": [{"code": "E_X", "path": "world.pops.0.pop_count"}]}
    diagnostic_targets.enrich(untouched, {}, None)
    assert untouched == {"errors": [{"code": "E_X", "path": "world.pops.0.pop_count"}]}


def test_diagnostic_without_a_drawn_node_still_names_the_field() -> None:
    """A Pop with no id is not on the graph: no node is invented for it."""
    doc = fixture_doc()
    doc["world"]["pops"][0]["pop_id"] = None
    session = SessionStore().open(yaml_text=dump(doc))
    errors = [e for e in session.validation["errors"] if (e.get("path") or "").startswith("world.pops.0")]
    assert errors
    for error in errors:
        assert error["node_id"] is None and error["field_path"].startswith("world.pops[0]")


# ====================================== export does not clear the dirty flag


def test_export_does_not_clear_the_dirty_flag(client: TestClient, drafts_dir: Path) -> None:
    """Spec 97 §Document model: a saved draft is not an export, and an export
    is not a save. After an export the draft is still unsaved."""
    session_id = open_ok(client, template=FIXTURE)["session_id"]
    previewed = client.post(f"/session/{session_id}/preview", json={"operations": [op("set_scenario", seed=4711)]})
    applied = client.post(f"/session/{session_id}/apply", json={"preview_id": previewed.json()["preview_id"]})
    assert applied.json()["dirty"] is True and applied.json()["valid"] is True

    exported = client.post(f"/session/{session_id}/export")
    assert exported.status_code == 200, exported.text
    assert exported.json()["exported"] is True and exported.json()["dirty"] is True
    assert get_state(client, session_id)["dirty"] is True
    # Closing still asks.
    asked = client.post(f"/session/{session_id}/close")
    assert asked.status_code == 409 and asked.json()["reason"] == "unsaved_changes"
    # Shutdown still writes it as an autosave draft.
    autosaved = store.autosave_dirty()
    assert [entry["autosave"] for entry in autosaved] == [True]
    assert len(list(drafts_dir.glob("*.draft.json"))) == 1
    # Only a save clears the flag; an export of a clean draft leaves it clean.
    assert client.post(f"/session/{session_id}/save").json()["dirty"] is False
    assert client.post(f"/session/{session_id}/export").json()["dirty"] is False
    assert client.post(f"/session/{session_id}/close").json()["closed"] is True
