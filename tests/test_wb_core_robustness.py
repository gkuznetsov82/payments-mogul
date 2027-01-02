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
from engine.world_builder import validation as wb_validation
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


# ===================================================== round 2 of the review

DEFAULT = "prototype_v3_runtime_example"
#: A text PyYAML scans and its constructor refuses: more digits than Python
#: converts to an integer.
TOO_MANY_DIGITS = "a: " + "9" * 5000 + "\n"
#: An integer the constructor does build and nothing can write as digits.
HUGE_HEX = "0x" + "F" * 6000
HUGE = int("F" * 6000, 16)


def default_doc() -> dict[str, Any]:
    return yaml.safe_load(template_yaml(DEFAULT))


# ------------------------------------ export-of-a-text-the-constructor-refuses


@pytest.mark.parametrize("text", ["a: [unclosed", TOO_MANY_DIGITS], ids=["unclosed", "too_many_digits"])
def test_export_of_a_text_that_does_not_parse_is_refused_not_a_fault(client: TestClient, text: str) -> None:
    """A text the YAML constructor refuses is refused like any text that does
    not parse: 409 `export_refused` with the diagnostics."""
    state = open_ok(client, yaml_text=text)
    assert state["document"]["parses"] is False
    assert [e["code"] for e in state["validation"]["errors"]] == ["E_YAML_PARSE"]
    answer = client.post(f"/session/{state['session_id']}/export")
    assert answer.status_code == 409, answer.text
    body = answer.json()
    assert body["ok"] is False and body["reason"] == "export_refused"
    assert body["session_id"] == state["session_id"]
    assert [e["code"] for e in body["errors"]] == ["E_YAML_PARSE"]
    assert body["errors"][0]["message"] == state["validation"]["errors"][0]["message"]
    # The same from the store, which the MCP server and the assistant call.
    with pytest.raises(EditorError) as refusal:
        SessionStore().open(yaml_text=text).export()
    assert refusal.value.status == 409 and refusal.value.reason == "export_refused"


def test_export_of_a_document_that_cannot_be_written_is_refused_not_a_fault(client: TestClient) -> None:
    """Whatever the loader says of an integer nothing can write as digits,
    the export is a refusal, not a server fault."""
    doc_text = template_yaml(FIXTURE)
    assert "seed:" in doc_text
    state = open_ok(client, yaml_text=doc_text.replace("seed:", f"seed: {HUGE_HEX} #", 1))
    assert state["document"]["parses"] is True
    answer = client.post(f"/session/{state['session_id']}/export")
    assert answer.status_code == 409, answer.text
    assert answer.json()["ok"] is False and answer.json()["reason"] == "export_refused"


# -------------------------------------------- integers-too-long-to-be-written


def test_json_safe_shows_an_integer_too_long_to_write() -> None:
    for value in (HUGE, -HUGE):
        shown = editor_api.json_safe(value)
        assert isinstance(shown, str)
        assert "integer too large to show" in shown and str(value.bit_length()) in shown
        assert len(shown) < 100
    body = editor_api.json_safe({"list": [HUGE, 1], "nested": {"deep": HUGE}, HUGE: "as a key", 7: "seven"})
    text = json.dumps(body)                                   # nothing in it raises
    assert text.count("integer too large to show") == 3
    assert body["7"] == "seven" and body["list"][1] == 1
    # An integer that can be written stays the integer it is, however large.
    for value in (0, -1, 2 ** 64, -(2 ** 64), 10 ** 600, 10 ** 4000):
        assert editor_api.json_safe(value) == value and type(editor_api.json_safe(value)) is int


def test_integer_too_long_to_write_opens_as_a_draft(client: TestClient) -> None:
    text = f"config_version: v0\nx: {HUGE_HEX}\n"
    response = client.post("/session/open", json={"yaml_text": text})
    assert response.status_code == 200, response.text
    state = response.json()
    assert state["document"]["yaml_text"] == text and state["document"]["parses"] is True
    assert "integer too large to show" in state["document"]["parsed"]["x"]
    assert state["valid"] is False
    session_id = state["session_id"]
    assert client.get("/session/current").json()["session_id"] == session_id
    assert get_state(client, session_id)["document"]["yaml_text"] == text
    # It saves as it is, and an operation on it is a refusal, not a fault:
    # the value cannot be written back into the YAML of the result.
    assert client.post(f"/session/{session_id}/save", json={}).status_code == 200
    preview = client.post(f"/session/{session_id}/preview", json={"operations": [op("set_scenario", seed=7)]})
    assert preview.status_code == 409, preview.text
    assert preview.json()["ok"] is False and preview.json()["reason"] == "document_unwritable"
    assert get_state(client, session_id)["pending_previews"] == []


# ---------------------------------------- a-failed-open-keeps-the-current-draft


def test_a_failed_open_leaves_the_earlier_draft_current(
        client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    earlier = open_ok(client, template=BLANK)["session_id"]
    assert client.get("/session/current").json()["session_id"] == earlier
    sessions_before = {s.session_id for s in store.sessions()}

    def cannot_write(body: Any, _depth: int = 0) -> Any:
        raise ValueError("Out of range float values are not JSON compliant")

    with monkeypatch.context() as patched:
        patched.setattr(editor_api, "json_safe", cannot_write)
        failed = client.post("/session/open", json={"template": FIXTURE})
        assert failed.status_code == 500 and failed.json()["reason"] == "internal_error"

    assert {s.session_id for s in store.sessions()} == sessions_before
    current = client.get("/session/current")
    assert current.status_code == 200 and current.json()["session_id"] == earlier
    assert store.current_ui_session() is store.get(earlier)


def test_withdrawing_an_unanswered_session_restores_the_current_ui_session() -> None:
    sessions = SessionStore()
    earlier = sessions.open(template=BLANK, origin="ui")
    unanswered = sessions.open(template=FIXTURE, origin="ui")
    assert sessions.current_ui_session() is unanswered
    sessions.withdraw(unanswered.session_id, ui_session_before=earlier)
    assert sessions.current_ui_session() is earlier and sessions.sessions() == [earlier]
    # A draft that was closed in the meantime is not brought back.
    again = sessions.open(template=FIXTURE, origin="ui")
    sessions.close(earlier.session_id)
    sessions.withdraw(again.session_id, ui_session_before=earlier)
    assert sessions.current_ui_session() is None and sessions.sessions() == []
    # With no draft before, there is none after.
    alone = sessions.open(template=BLANK, origin="ui")
    sessions.withdraw(alone.session_id, ui_session_before=None)
    assert sessions.current_ui_session() is None
    # A session the UI did not open leaves the UI's draft alone.
    ui = sessions.open(template=BLANK, origin="ui")
    other = sessions.open(template=BLANK, origin="mcp")
    sessions.withdraw(other.session_id, ui_session_before=None)
    assert sessions.current_ui_session() is ui


# --------------------------------------------- numbers-too-large-to-be-used


LIMIT = 2 ** 63


@pytest.mark.parametrize("token", ["9" * 4000, "-" + "9" * 4000, str(LIMIT + 1), "1e30"],
                         ids=["4000_digits", "minus_4000_digits", "above_the_limit", "float"])
def test_numbers_too_large_are_refused_over_rest(client: TestClient, token: str) -> None:
    state = open_ok(client, template=FIXTURE)
    session_id = state["session_id"]
    pop_id = state["document"]["parsed"]["world"]["pops"][0]["pop_id"]
    for argument in ("pop_count", "daily_transact_amount"):
        body = '{"operations":[{"op":"update_pop","args":{"pop_id":"%s","%s":%s}}]}' % (pop_id, argument, token)
        refusal = refused(raw_preview(client, session_id, body), "invalid_argument")
        assert refusal["operation"] == "update_pop" and refusal["details"]["argument"] == argument
        assert "too large" in refusal["message"] and "2**63" in refusal["message"]
    after = get_state(client, session_id)
    assert after["pending_previews"] == [] and after["revision"] == state["revision"]


@pytest.mark.parametrize(
    "value", [LIMIT + 1, -LIMIT - 1, 10 ** 4000, -(10 ** 4000), HUGE, 1e30, -1e30],
    ids=["above_the_limit", "below_minus_the_limit", "4001_digits", "minus_4001_digits", "24000_bits",
         "float", "negative_float"])
def test_numbers_too_large_are_refused_wherever_they_sit(value: Any) -> None:
    spec = spec_of({
        "count": registry.INTEGER,
        "rate": registry.NUMBER,
        "amount": registry.MONEY,
        "rows": registry.array_of({"type": "object", "properties": {"share": registry.NUMBER}}),
        "free": registry.OBJECT,
    })
    for args in (
        {"count": value},
        {"rate": value},
        {"amount": value},
        {"amount": {"amount": value, "currency": "USD"}},
        {"rows": [{"share": 0.5}, {"share": value}]},
        {"free": {"anything": {"deep": [1, [value]]}}},
    ):
        with pytest.raises(OperationError) as refusal:
            registry.check_arguments(spec, args)
        error = refusal.value
        assert error.reason == "invalid_argument", (args.keys(), error.message)
        assert error.details["argument"] == next(iter(args))
        assert f"argument '{next(iter(args))}'" in error.message and "too large" in error.message
        assert len(error.message) < 300                      # the number itself is not printed


def test_numbers_at_the_limit_are_not_refused_for_their_size() -> None:
    spec = spec_of({"count": registry.INTEGER, "rate": registry.NUMBER})
    for value in (LIMIT, -LIMIT, 2 ** 53, 0, -1):
        assert registry.check_arguments(spec, {"count": value, "rate": value}) == {"count": value, "rate": value}
    assert registry.check_arguments(spec, {"rate": float(LIMIT)}) == {"rate": float(LIMIT)}


# ------------------------------------ request-bodies-FastAPI-refuses-with-NaN


def test_a_request_body_of_the_wrong_shape_is_a_structured_refusal(client: TestClient) -> None:
    state = open_ok(client, template=FIXTURE)
    session_id = state["session_id"]
    sessions_before = {s.session_id for s in store.sessions()}
    cases = (
        (f"/session/{session_id}/preview", '{"operations": NaN}', "operations"),
        (f"/session/{session_id}/preview", '{"operations": "set_scenario"}', "operations"),
        (f"/session/{session_id}/preview", '{"operations": %s}' % ("9" * 4000), "operations"),
        (f"/session/{session_id}/preview", '{}', "operations"),
        ("/session/open", '{"label": NaN}', "label"),
        ("/session/open", '{"yaml_text": -Infinity}', "yaml_text"),
        (f"/session/{session_id}/save", '{"include_history": NaN}', "include_history"),
        (f"/session/{session_id}/apply", '{"preview_id": [Infinity]}', "preview_id"),
        (f"/session/{session_id}/close", '{"on_dirty": 1e999}', "on_dirty"),
    )
    for path, raw_body, field in cases:
        response = client.post(path, content=raw_body, headers=JSON_HEADERS)
        assert response.status_code == 422, (path, raw_body, response.text)
        body = response.json()
        assert body["ok"] is False and body["reason"] == "invalid_request", (path, raw_body, body)
        assert isinstance(body["message"], str) and field in body["message"]
        assert body["errors"] and all(error["loc"][0] == "body" for error in body["errors"])
        assert any(field in error["loc"] for error in body["errors"])
        assert all(isinstance(error["msg"], str) and error["type"] for error in body["errors"])
    # A body that is not JSON at all is the same refusal.
    broken = client.post(f"/session/{session_id}/preview", content='{"operations": [', headers=JSON_HEADERS)
    assert broken.status_code == 422 and broken.json()["reason"] == "invalid_request"
    # A query value of the wrong shape too.
    missing = client.get(f"/session/{session_id}/entity")
    assert missing.status_code == 422 and missing.json()["reason"] == "invalid_request"
    assert all(error["loc"][0] == "query" for error in missing.json()["errors"])
    # Nothing was opened, previewed, saved or closed by any of them.
    assert {s.session_id for s in store.sessions()} == sessions_before
    after = get_state(client, session_id)
    assert after["pending_previews"] == [] and after["draft_id"] is None
    assert after["revision"] == state["revision"]


def test_the_viewer_routes_answer_a_malformed_body_as_before(client: TestClient) -> None:
    text = template_yaml(FIXTURE)
    for route in ("/validate", "/normalize", "/analyze"):
        assert client.post(route, json={"yaml_text": text}).json()["valid"] is True
        for raw_body in ('{"yaml_text": NaN}', '{"other": 1}', '[1]'):
            answer = client.post(route, content=raw_body, headers=JSON_HEADERS)
            assert answer.status_code == 400, (route, raw_body, answer.text)
            assert isinstance(answer.json()["detail"], str)


# ------------------------------------------- money-object-takes-no-other-key


def _money_object_forms(schema: Any) -> Iterator[dict[str, Any]]:
    """Every `{amount, currency}` object form inside a parameter schema."""
    if isinstance(schema, dict):
        properties = schema.get("properties")
        if schema.get("type") == "object" and isinstance(properties, dict) and set(properties) == {"amount", "currency"}:
            yield schema
        for value in schema.values():
            yield from _money_object_forms(value)
    elif isinstance(schema, list):
        for value in schema:
            yield from _money_object_forms(value)


def test_money_object_takes_only_amount_and_currency(client: TestClient) -> None:
    state = open_ok(client, template=FIXTURE)
    session_id = state["session_id"]
    parsed = state["document"]["parsed"]
    pop_id = parsed["world"]["pops"][0]["pop_id"]
    currency = parsed["money"]["default_currency"]
    stray = op("update_pop", pop_id=pop_id, daily_transact_amount={"amount": 5, "currency": currency, "per": "day"})
    refusal = refused(client.post(f"/session/{session_id}/preview", json={"operations": [stray]}), "unknown_argument")
    assert refusal["details"]["argument"] == "daily_transact_amount"
    assert refusal["details"]["unknown"] == ["per"] and refusal["details"]["accepted"] == ["amount", "currency"]
    assert "'per'" in refusal["message"]
    assert get_state(client, session_id)["pending_previews"] == []
    # Both forms a money field has are still taken.
    for amount in (5, 5.5, {"amount": 5, "currency": currency}):
        fine = client.post(f"/session/{session_id}/preview", json={"operations": [
            op("update_pop", pop_id=pop_id, daily_transact_amount=amount)]})
        assert fine.status_code == 200, fine.text
    # Every money argument of the catalog is closed, wherever it is declared.
    forms = [(spec.name, form) for spec in registry.all_specs() for form in _money_object_forms(spec.params)]
    assert len(forms) > 5
    assert [name for name, form in forms if form.get("additionalProperties") is not False] == []


# -------------------------------- diagnostic-of-a-row-whose-id-is-not-unique


def test_diagnostic_of_a_row_whose_id_is_not_unique_names_no_node_and_no_field() -> None:
    doc = default_doc()
    twin = copy.deepcopy(doc["world"]["pops"][0])
    twin["pop_count"] = -4
    doc["world"]["pops"].append(twin)
    index = len(doc["world"]["pops"]) - 1
    session = SessionStore().open(yaml_text=dump(doc))
    for report in (session.validation, session.analysis, session.state()["validation"]):
        error = _error(report, "E_POP_COUNT_INVALID")
        assert error["path"] == f"world.pops.{index}.pop_count"
        # Not the node of the first row, and not a path no pane has.
        assert error["node_id"] is None and error["graph_view"] == "topology"
        assert "field_path" not in error

    # The same for a product that shares its id inside one vendor, and for
    # anything under a vendor that shares its id.
    for twin_of in ("product", "vendor"):
        doc = fixture_doc()
        vi, pi = next((vi, pi) for vi, vendor in enumerate(doc["world"]["vendor_agents"])
                      for pi, product in enumerate(vendor["products"]) if "onboarding_friction" in product)
        vendor = doc["world"]["vendor_agents"][vi]
        if twin_of == "product":
            vendor["products"].append(copy.deepcopy(vendor["products"][pi]))
            vendor["products"][-1]["onboarding_friction"] = {"min": 0.9, "max": 0.1}
            where = f"world.vendor_agents.{vi}.products.{len(vendor['products']) - 1}."
        else:
            doc["world"]["vendor_agents"].append(copy.deepcopy(vendor))
            doc["world"]["vendor_agents"][-1]["products"][pi]["onboarding_friction"] = {"min": 0.9, "max": 0.1}
            where = f"world.vendor_agents.{len(doc['world']['vendor_agents']) - 1}.products.{pi}."
        error = _error(SessionStore().open(yaml_text=dump(doc)).validation, "E_FRICTION_RANGE_INVALID")
        assert error["path"].startswith(where), (twin_of, error["path"])
        assert error["node_id"] is None and error["graph_view"] == "topology" and "field_path" not in error


def test_diagnostic_under_a_row_with_its_own_id_keeps_its_target_beside_twin_rows() -> None:
    """Only the rows the node is named from count: a Pop with its own id is
    still the target when two rows of a list inside it share an id."""
    doc = fixture_doc()
    pop = doc["world"]["pops"][0]
    pop["product_links"].append(copy.deepcopy(pop["product_links"][0]))
    last = len(pop["product_links"]) - 1
    session = SessionStore().open(yaml_text=dump(doc))
    given = {"code": "E_X", "path": f"world.pops.0.product_links.{last}.daily_onboard", "node_id": None}
    diagnostic_targets.enrich({"errors": [given]}, session.analysis, doc)
    assert given["node_id"] == f"pop:{pop['pop_id']}" and given["graph_view"] == "topology"
    assert given["field_path"] == f"world.pops[{pop['pop_id']}].product_links[{last}].daily_onboard"


# -------------------------------- diagnostic-whose-loader-path-has-no-index


def _one_error(doc: dict[str, Any], code: str) -> tuple[Any, dict[str, Any]]:
    session = SessionStore().open(yaml_text=dump(doc))
    error = _error(session.validation, code)
    assert "[]" in error["path"]                       # the loader named no index
    assert _error(session.analysis, code).get("node_id") == error.get("node_id")
    return session, error


def test_diagnostic_without_an_index_names_the_one_row_its_message_means() -> None:
    # A Pop's region.
    doc = fixture_doc()
    pop = doc["world"]["pops"][-1]
    pop["region_id"] = "region_nowhere"
    session, error = _one_error(doc, "E_REGION_NOT_FOUND")
    assert error["path"] == "world.pops[].region_id"                 # the loader's path is kept
    assert error["node_id"] == f"pop:{pop['pop_id']}" and error["graph_view"] == "topology"
    assert error["field_path"] == f"world.pops[{pop['pop_id']}].region_id"
    assert error["node_id"] in {n["id"] for n in session.analysis["graph"]["nodes"]}

    # A product's profile.
    # (the first product whose missing profile is the error the loader reports)
    for vi, pi in [(vi, pi) for vi, v in enumerate(fixture_doc()["world"]["vendor_agents"])
                   for pi, p in enumerate(v["products"]) if p.get("pipeline_profile_id")]:
        doc = fixture_doc()
        vendor = doc["world"]["vendor_agents"][vi]
        product = vendor["products"][pi]
        product["pipeline_profile_id"] = "profile_nowhere"
        codes = [e["code"] for e in SessionStore().open(yaml_text=dump(doc)).validation["errors"]]
        if "E_PIPELINE_PROFILE_NOT_FOUND" in codes:
            break
    session, error = _one_error(doc, "E_PIPELINE_PROFILE_NOT_FOUND")
    assert error["node_id"] == f"product:{vendor['vendor_id']}/{product['product_id']}"
    assert error["graph_view"] == "topology"
    assert error["field_path"] == (f"world.vendor_agents[{vendor['vendor_id']}]"
                                   f".products[{product['product_id']}].pipeline_profile_id")
    assert names_a_field(error["field_path"], pane_paths(inspect_mod.inspect_node(session, error["node_id"])))

    # A posting rule's ledger: the rule's own node in the profile's view.
    doc = fixture_doc()
    pi = max(i for i, profile in enumerate(doc["pipeline"]["pipeline_profiles"]) if profile.get("posting_rules"))
    profile = doc["pipeline"]["pipeline_profiles"][pi]
    ri = len(profile["posting_rules"]) - 1
    profile["posting_rules"][ri]["source_ledger_ref"] = "ledger_nowhere"
    session, error = _one_error(doc, "E_LEDGER_REF_NOT_FOUND")
    assert error["path"] == "pipeline.pipeline_profiles[].posting_rules[].source_ledger_ref"
    assert error["graph_view"] == "pipeline"
    assert error["field_path"] == (f"pipeline.pipeline_profiles[{profile['pipeline_profile_id']}]"
                                   f".posting_rules[{ri}].source_ledger_ref")
    view = next(v for v in session.analysis["pipeline_views"] if v["profile_id"] == profile["pipeline_profile_id"])
    assert error["node_id"] in {n["id"] for n in view["nodes"]}
    pane = inspect_mod.inspect_node(session, error["node_id"])
    assert pane["kind"] == "pv_posting" and error["field_path"] in pane_paths(pane)

    # It reaches a preview as it reaches an open.
    session = SessionStore().open(template=FIXTURE)
    pop_id = session.doc["world"]["pops"][0]["pop_id"]
    body = session.preview([op("update_pop", pop_id=pop_id, region_id="region_nowhere")])
    previewed = _error(body["validation"], "E_REGION_NOT_FOUND")
    assert previewed["node_id"] == f"pop:{pop_id}" and previewed["field_path"] == f"world.pops[{pop_id}].region_id"


def test_diagnostic_without_an_index_uses_the_owner_the_message_names() -> None:
    # Every Pop names the same unknown region: the loader's message names one Pop.
    doc = fixture_doc()
    assert len(doc["world"]["pops"]) > 1
    for pop in doc["world"]["pops"]:
        pop["region_id"] = "region_nowhere"
    _, error = _one_error(doc, "E_REGION_NOT_FOUND")
    named = [p["pop_id"] for p in doc["world"]["pops"] if f"'{p['pop_id']}'" in error["message"]]
    assert len(named) == 1
    assert error["node_id"] == f"pop:{named[0]}" and error["field_path"] == f"world.pops[{named[0]}].region_id"

    # Two profiles name the same undefined ledger: the profile of the message.
    doc = fixture_doc()
    profiles = [p for p in doc["pipeline"]["pipeline_profiles"] if p.get("posting_rules")]
    assert len(profiles) > 1
    for profile in profiles:
        profile["posting_rules"][0]["destination_ledger_ref"] = "ledger_nowhere"
    session, error = _one_error(doc, "E_LEDGER_REF_NOT_FOUND")
    named = [p["pipeline_profile_id"] for p in profiles if f"'{p['pipeline_profile_id']}'" in error["message"]]
    assert len(named) == 1
    assert error["field_path"] == f"pipeline.pipeline_profiles[{named[0]}].posting_rules[0].destination_ledger_ref"
    assert inspect_mod.inspect_node(session, error["node_id"])["kind"] == "pv_posting"

    # A ledger another profile defines is still undefined in this one.
    doc = fixture_doc()
    with_ledgers = [p for p in doc["pipeline"]["pipeline_profiles"]
                    if p.get("posting_rules") and p.get("ledger_construction")]
    here, there = with_ledgers[0], with_ledgers[1]
    foreign = next(l["ledger_ref"] for l in there["ledger_construction"]
                   if l["ledger_ref"] not in {x["ledger_ref"] for x in here["ledger_construction"]})
    here["posting_rules"][0]["source_ledger_ref"] = foreign
    _, error = _one_error(doc, "E_LEDGER_REF_NOT_FOUND")
    assert error["field_path"] == (f"pipeline.pipeline_profiles[{here['pipeline_profile_id']}]"
                                   ".posting_rules[0].source_ledger_ref")


def test_diagnostic_without_an_index_names_nothing_when_the_row_is_in_doubt() -> None:
    # Two rules of one profile name the same undefined ledger.
    doc = fixture_doc()
    profile = next(p for p in doc["pipeline"]["pipeline_profiles"] if len(p.get("posting_rules") or []) > 1)
    for rule in profile["posting_rules"][:2]:
        rule["source_ledger_ref"] = "ledger_nowhere"
    _, error = _one_error(doc, "E_LEDGER_REF_NOT_FOUND")
    assert error["node_id"] is None and "field_path" not in error and error["graph_view"] == "pipeline"

    doc = fixture_doc()
    pops = doc["world"]["pops"]
    regions = [{"region_id": "region_here", "calendar_id": "calendar_here"}]
    doc["regions"] = regions
    analysis = SessionStore().open(template=FIXTURE).analysis
    path = "world.pops[].region_id"

    def enriched(code: str, message: str, **changes: Any) -> dict[str, Any]:
        given = {"code": code, "message": message, "path": path, "node_id": None, "graph_view": "topology"}
        document = copy.deepcopy(doc)
        document["world"]["pops"][0].update(changes)
        diagnostic_targets.enrich({"errors": [given]}, analysis, document)
        return given

    pop_id = pops[0]["pop_id"]
    message = f"Pop '{pop_id}' references unknown region 'region_nowhere'"
    # The case that is named, for contrast.
    assert enriched("E_REGION_NOT_FOUND", message, region_id="region_nowhere")["node_id"] == f"pop:{pop_id}"
    for given in (
        # A code that does not say a reference was not found.
        enriched("E_REGION_INVALID", message, region_id="region_nowhere"),
        # No row holds the value the message quotes.
        enriched("E_REGION_NOT_FOUND", message, region_id="region_elsewhere"),
        # No message to read.
        enriched("E_REGION_NOT_FOUND", "", region_id="region_nowhere"),
    ):
        assert given["node_id"] is None and "field_path" not in given, given
    # Whether the quoted value resolves is not judged: the loader said it does
    # not, and the one row that holds it is the row the message means.
    resolving = enriched("E_REGION_NOT_FOUND", f"Pop '{pop_id}' references unknown region 'region_here'",
                         region_id="region_here")
    assert resolving["node_id"] == f"pop:{pop_id}" and resolving["field_path"] == f"world.pops[{pop_id}].region_id"
    # A last key that is no reference to the rows of another list.
    plain = {"code": "E_POP_NOT_FOUND", "message": f"Pop '{pop_id}' has no label '{pops[0].get('pop_label')}'",
             "path": "world.pops[].pop_label", "node_id": None}
    diagnostic_targets.enrich({"errors": [plain]}, analysis, doc)
    assert plain["node_id"] is None and "field_path" not in plain
    # The row a list defines itself is never a reference to that list.
    own = {"code": "E_REGION_NOT_FOUND", "message": "Region 'region_here' not found",
           "path": "regions[].region_id", "node_id": None}
    diagnostic_targets.enrich({"errors": [own]}, analysis, doc)
    assert own["node_id"] is None and "field_path" not in own


# ===================================================== round 3 of the review

# ------------------------- a-path-without-an-index-never-names-the-wrong-row


def _profile_with_posting_rules(doc: dict[str, Any], at_least: int) -> dict[str, Any]:
    return next(p for p in doc["pipeline"]["pipeline_profiles"] if len(p.get("posting_rules") or []) >= at_least)


def test_diagnostic_without_an_index_is_not_misled_by_a_row_that_quotes_the_owner() -> None:
    """The rule that holds the undefined ledger sits beside a rule whose
    ledger is the profile's own id (quoted in the message as the owner) and a
    map row that names the same undefined ledger. The other rule is never
    the target."""
    doc = fixture_doc()
    profile = _profile_with_posting_rules(doc, 2)
    profile_id = profile["pipeline_profile_id"]
    profile["posting_rules"][0]["source_ledger_ref"] = "ghost"
    profile["posting_rules"][1]["source_ledger_ref"] = profile_id
    profile.setdefault("ledger_value_container_map", []).append(
        {"ledger_ref": "ghost", "container_ref": "x", "mapping_mode": "one_to_one"})
    session, error = _one_error(doc, "E_LEDGER_REF_NOT_FOUND")
    assert error["message"] == f"Profile '{profile_id}': posting_rules.source_ledger_ref 'ghost' not defined"
    assert error["field_path"] == f"pipeline.pipeline_profiles[{profile_id}].posting_rules[0].source_ledger_ref"
    assert inspect_mod.inspect_node(session, error["node_id"])["kind"] == "pv_posting"
    assert error["node_id"].endswith(":0")


def test_diagnostic_without_an_index_names_nothing_when_two_rows_hold_quoted_values() -> None:
    """An opening row names a container another profile defines; a second
    row of the same product names the product's own profile id, which the
    message quotes too. Two rows hold a quoted value: no row is named."""
    doc = fixture_doc()
    profiles = doc["pipeline"]["pipeline_profiles"]
    vendor, product = next(
        (v, p) for v in doc["world"]["vendor_agents"] for p in v["products"]
        if (p.get("pipeline_role_bindings") or {}).get("value_container_balances"))
    own = product["pipeline_profile_id"]
    own_refs = {c["container_ref"] for pr in profiles if pr["pipeline_profile_id"] == own
                for c in pr.get("value_container_construction") or []}
    foreign = next(c["container_ref"] for pr in profiles if pr["pipeline_profile_id"] != own
                   for c in pr.get("value_container_construction") or [] if c["container_ref"] not in own_refs)
    balances = product["pipeline_role_bindings"]["value_container_balances"]
    row0, row1 = copy.deepcopy(balances[0]), copy.deepcopy(balances[0])
    row0["container_ref"], row1["container_ref"] = foreign, own
    product["pipeline_role_bindings"]["value_container_balances"] = [row0, row1] + balances
    _, error = _one_error(doc, "E_CONTAINER_REF_NOT_FOUND")
    assert f"'{foreign}'" in error["message"] and f"'{own}'" in error["message"]
    assert error["path"].endswith("value_container_balances[].container_ref")
    # No row and no field. The party the message names is still opened: the
    # product both rows belong to (spec 104 §Checks, Open party).
    assert "field_path" not in error, error
    assert f"Vendor '{vendor['vendor_id']}' product '{product['product_id']}'" in error["message"]
    assert error["node_id"] == f"product:{vendor['vendor_id']}/{product['product_id']}"
    assert error["graph_view"] == "topology"

    # One row alone that holds the quoted value is named, whatever defines it elsewhere.
    doc = fixture_doc()
    vendor, product = next(
        (v, p) for v in doc["world"]["vendor_agents"] for p in v["products"]
        if (p.get("pipeline_role_bindings") or {}).get("value_container_balances"))
    product["pipeline_role_bindings"]["value_container_balances"][0]["container_ref"] = foreign
    _, error = _one_error(doc, "E_CONTAINER_REF_NOT_FOUND")
    assert error["node_id"] == f"product:{vendor['vendor_id']}/{product['product_id']}"
    assert error["field_path"].startswith(
        f"world.vendor_agents[{vendor['vendor_id']}].products[{product['product_id']}]"
        ".pipeline_role_bindings.value_container_balances[")
    assert error["field_path"].endswith(".container_ref")


def test_diagnostic_without_an_index_reads_the_owner_before_the_value() -> None:
    """Two Pops name each other's id as their region. The message is about
    the first: its id is quoted as the owner, the other's as the value."""
    doc = fixture_doc()
    first, second = doc["world"]["pops"][0], doc["world"]["pops"][1]
    first["region_id"], second["region_id"] = second["pop_id"], first["pop_id"]
    _, error = _one_error(doc, "E_REGION_NOT_FOUND")
    assert error["message"] == f"Pop '{first['pop_id']}' references unknown region '{second['pop_id']}'"
    assert error["node_id"] == f"pop:{first['pop_id']}"
    assert error["field_path"] == f"world.pops[{first['pop_id']}].region_id"

    # A Pop whose region is its own id: one quote names it, the next is its value.
    doc = fixture_doc()
    pop = doc["world"]["pops"][-1]
    pop["region_id"] = pop["pop_id"]
    _, error = _one_error(doc, "E_REGION_NOT_FOUND")
    assert error["node_id"] == f"pop:{pop['pop_id']}"


def test_diagnostic_without_an_index_names_the_row_in_the_plain_cases() -> None:
    def with_regions(doc: dict[str, Any]) -> None:
        doc["calendars"] = [{"calendar_id": "calendar_here", "weekend_profile": "sat_sun"}]
        doc["regions"] = [{"region_id": "region_here", "calendar_id": "calendar_here"},
                          {"region_id": "region_there", "calendar_id": "calendar_here"}]

    # A vendor's region, among vendors and Pops whose region is defined.
    doc = fixture_doc()
    with_regions(doc)
    for entity in doc["world"]["vendor_agents"] + doc["world"]["pops"]:
        entity["region_id"] = "region_here"
    vendor = doc["world"]["vendor_agents"][-1]
    vendor["region_id"] = "region_nowhere"
    session, error = _one_error(doc, "E_REGION_NOT_FOUND")
    assert error["path"] == "world.vendor_agents[].region_id"
    assert error["node_id"] == f"vendor:{vendor['vendor_id']}" and error["graph_view"] == "topology"
    assert error["field_path"] == f"world.vendor_agents[{vendor['vendor_id']}].region_id"
    assert error["node_id"] in {n["id"] for n in session.analysis["graph"]["nodes"]}

    # A Pop's region, likewise.
    doc = fixture_doc()
    with_regions(doc)
    for entity in doc["world"]["vendor_agents"] + doc["world"]["pops"]:
        entity["region_id"] = "region_there"
    pop = doc["world"]["pops"][-1]
    pop["region_id"] = "region_nowhere"
    _, error = _one_error(doc, "E_REGION_NOT_FOUND")
    assert error["node_id"] == f"pop:{pop['pop_id']}" and error["field_path"] == f"world.pops[{pop['pop_id']}].region_id"

    # A region's calendar.
    doc = fixture_doc()
    with_regions(doc)
    doc["regions"][1]["calendar_id"] = "calendar_nowhere"
    _, error = _one_error(doc, "E_CALENDAR_NOT_FOUND")
    assert error["path"] == "regions[].calendar_id"
    assert error["node_id"] == "region:region_there" and error["field_path"] == "regions[region_there].calendar_id"

    # A posting rule's source and destination ledger.
    for side in ("source_ledger_ref", "destination_ledger_ref"):
        doc = fixture_doc()
        profile = _profile_with_posting_rules(doc, 3)
        profile["posting_rules"][2][side] = "ledger_nowhere"
        session, error = _one_error(doc, "E_LEDGER_REF_NOT_FOUND")
        assert error["path"] == f"pipeline.pipeline_profiles[].posting_rules[].{side}"
        assert error["field_path"] == (
            f"pipeline.pipeline_profiles[{profile['pipeline_profile_id']}].posting_rules[2].{side}")
        assert inspect_mod.inspect_node(session, error["node_id"])["kind"] == "pv_posting"


# ------------------------------------------- exportable-says-what-export-does


def _huge_seed_text() -> str:
    text = template_yaml(FIXTURE)
    assert text.count("seed:") == 1
    return text.replace("seed:", f"seed: {HUGE_HEX} #", 1)


def test_exportable_is_false_when_the_export_would_be_refused(client: TestClient) -> None:
    """The loader accepts a seed too long to be written as digits and the
    normalizer cannot write it: the draft is valid, as `POST /validate`
    says, and it is not exportable. The refusal names the value."""
    text = _huge_seed_text()
    report = client.post("/validate", json={"yaml_text": text}).json()
    assert report["valid"] is True
    state = open_ok(client, yaml_text=text)
    assert state["valid"] is True and state["validation"]["valid"] is True
    assert state["validation"]["errors"] == []
    assert state["exportable"] is False
    blockers = state["export_blockers"]
    assert [b["code"] for b in blockers] == ["EXPORT_VALUE_UNWRITABLE"]
    assert blockers[0]["path"] == "scenario.seed" and blockers[0]["severity"] == "error"
    assert "scenario.seed" in blockers[0]["message"] and "24000 bits" in blockers[0]["message"]
    assert not blockers[0]["code"].startswith("E_")            # no validation code
    session_id = state["session_id"]
    assert get_state(client, session_id)["exportable"] is False

    answer = client.post(f"/session/{session_id}/export")
    assert answer.status_code == 409, answer.text
    body = answer.json()
    assert body["ok"] is False and body["reason"] == "export_refused"
    assert body["errors"] == blockers                         # the list the UI shows
    # The same from the store, which the MCP server and the assistant call.
    session = store.get(session_id)
    assert session.valid is True and session.exportable is False
    with pytest.raises(EditorError) as refusal:
        session.export()
    assert refusal.value.to_dict()["errors"] == session.export_blockers


def test_exportable_agrees_with_export_for_valid_and_invalid_drafts(client: TestClient) -> None:
    fine = open_ok(client, template=FIXTURE)
    assert fine["valid"] is True and fine["exportable"] is True and fine["export_blockers"] == []
    assert client.post(f"/session/{fine['session_id']}/export").status_code == 200

    broken = open_ok(client, template=BLANK)
    assert broken["valid"] is False and broken["exportable"] is False
    # Hard errors are in `validation`; they are not repeated as blockers.
    assert broken["export_blockers"] == []
    answer = client.post(f"/session/{broken['session_id']}/export")
    assert answer.status_code == 409
    assert [e["code"] for e in answer.json()["errors"]] == [e["code"] for e in broken["validation"]["errors"]]

    # An unwritable value in a draft with hard errors: the loader's errors come first.
    odd = open_ok(client, yaml_text=f"config_version: v0\nx: {HUGE_HEX}\n")
    assert odd["valid"] is False and odd["exportable"] is False and odd["export_blockers"] == []


def test_exportable_follows_the_document_through_undo_and_redo(client: TestClient) -> None:
    session = SessionStore().open(template=FIXTURE)
    assert session.exportable is True
    pop_id = session.doc["world"]["pops"][0]["pop_id"]
    session.apply(session.preview([op("update_pop", pop_id=pop_id, region_id="region_nowhere")])["preview_id"])
    assert session.valid is False and session.exportable is False
    assert session.undo_last()["exportable"] is True
    assert session.redo_last()["exportable"] is False


def test_exportable_is_decided_when_the_document_is_set_not_when_the_state_is_read(
        monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.world_builder.editor import session as session_mod

    calls: list[int] = []
    normalize = session_mod.normalize_yaml_string

    def counted(text: str) -> Any:
        calls.append(1)
        return normalize(text)

    monkeypatch.setattr(session_mod, "normalize_yaml_string", counted)
    session = SessionStore().open(template=FIXTURE)
    assert len(calls) == 1
    for _ in range(3):
        assert session.state()["exportable"] is True
    assert len(calls) == 1
    pop_id = session.doc["world"]["pops"][0]["pop_id"]
    body = session.preview([op("update_pop", pop_id=pop_id, pop_label="Renamed for the count")])
    assert len(calls) == 1                                   # a preview is not the document
    session.apply(body["preview_id"])
    assert len(calls) == 2 and session.state()["exportable"] is True and len(calls) == 2


# ----------------------------------------- json_safe-on-sets-and-huge-keys


def test_json_safe_writes_a_set_that_holds_an_integer_too_long_to_write() -> None:
    for members in ({HUGE}, {HUGE, -HUGE, 3, "a"}, frozenset({(1, HUGE), (2, 3)})):
        shown = editor_api.json_safe({"x": members})
        json.dumps(shown)                                      # nothing in it raises
        assert len(shown["x"]) == len(members)
    assert editor_api.json_safe({HUGE, 3}) == sorted(
        [editor_api.json_safe(HUGE), 3], key=repr)
    # The order of a set that could always be written is unchanged.
    assert editor_api.json_safe({"b", "a", 3}) == [json.loads(json.dumps(v)) for v in sorted({"b", "a", 3}, key=repr)]


def test_json_safe_keeps_distinct_integers_too_long_to_write_distinct() -> None:
    values = [HUGE, -HUGE, HUGE - 1, HUGE >> 1, HUGE ^ (0xF << 23990)]
    texts = [editor_api.json_safe(v) for v in values]
    assert all(isinstance(t, str) and "integer too large to show" in t and len(t) < 100 for t in texts)
    assert len(set(texts)) == len(values)                      # sign, size, first and last digits
    assert "-0x" in texts[1] and "-0x" not in texts[0]
    keyed = editor_api.json_safe({v: i for i, v in enumerate(values)})
    assert sorted(keyed.values()) == list(range(len(values)))  # no key collapsed
    # Two keys that read the same stay two entries, whatever they are.
    twins = editor_api.json_safe({HUGE: "a", HUGE ^ (1 << 12000): "b", 1: "one", "1": "text one"})
    assert sorted(twins.values()) == ["a", "b", "one", "text one"]
    assert twins["1"] == "one" and twins["1 (2)"] == "text one"


def test_a_set_of_integers_too_long_to_write_opens_as_a_draft(client: TestClient) -> None:
    text = "config_version: v0\nx: !!set\n  ? " + HUGE_HEX + "\n"
    response = client.post("/session/open", json={"yaml_text": text})
    assert response.status_code == 200, response.text
    state = response.json()
    assert state["document"]["parses"] is True and state["document"]["yaml_text"] == text
    assert len(state["document"]["parsed"]["x"]) == 1
    assert "integer too large to show" in state["document"]["parsed"]["x"][0]
    assert client.get("/session/current").json()["session_id"] == state["session_id"]

    # Two keys too long to write, of one size and opposite sign, stay two keys.
    text = f"config_version: v0\nx:\n  ? {HUGE_HEX}\n  : plus\n  ? -{HUGE_HEX}\n  : minus\n"
    state = open_ok(client, yaml_text=text)
    assert sorted(state["document"]["parsed"]["x"].values()) == ["minus", "plus"]


# ---------------- a-diagnostic-with-no-path-names-the-party-its-message-quotes
# Spec 104 §Checks and acceptance criterion 7: "Open party opens the party the
# diagnostic names"; spec 74: "Diagnostics must support opening the named
# party and, when a graph target exists, focusing that target". The loader's
# warnings carry no path; they quote the id. The hint is given by the
# validation every reader gets, so a session and the viewer say the same.


def _pathless(message: Any, **more: Any) -> wb_validation.Diagnostic:
    return wb_validation.Diagnostic(code="W_SOMETHING", message=message, severity="warning", **more)


def test_c104_7_the_warning_of_the_default_world_names_its_pop(client: TestClient) -> None:
    text = template_yaml(DEFAULT)
    session = SessionStore().open(template=DEFAULT)
    pop_id = session.doc["world"]["pops"][0]["pop_id"]
    for report in (session.validation, session.analysis):
        (warning,) = report["warnings"]
        assert warning["path"] is None and f"Pop '{pop_id}'" in warning["message"]
        # The party is named; no field is: the message gives no location.
        assert warning["node_id"] == f"pop:{pop_id}" and warning["graph_view"] == "topology"
        assert warning["section"] is None and "field_path" not in warning
    # The node is one the graph draws.
    assert any(n["id"] == f"pop:{pop_id}" for n in session.analysis["graph"]["nodes"])
    # The state the page reads carries it, and the viewer says the same as the session.
    state = open_ok(client, template=DEFAULT)
    (warning,) = state["validation"]["warnings"]
    assert warning["node_id"] == f"pop:{pop_id}" and warning["graph_view"] == "topology"
    assert client.post("/validate", json={"yaml_text": text}).json() == state["validation"]
    assert client.post("/analyze", json={"yaml_text": text}).json() == state["analysis"]
    # A diagnostic that names no party gets none: the blank world, the fixture's pacing warnings.
    (error,) = SessionStore().open(template=BLANK).validation["errors"]
    assert error["path"] is None and error["node_id"] is None and error["graph_view"] is None
    fixture = SessionStore().open(template=FIXTURE)
    assert fixture.validation["warnings"]
    assert all(w["node_id"] is None and w["graph_view"] is None for w in fixture.validation["warnings"])


def test_a_warning_that_names_a_vendor_and_its_product_names_the_product() -> None:
    """A real warning of the loader with two quoted ids: the product of a
    world whose card has no balance container."""
    text = (Path(__file__).resolve().parents[1] / "configs" / "prototype_v0.yaml").read_text(encoding="utf-8")
    doc = yaml.safe_load(text)
    vendor = doc["world"]["vendor_agents"][0]
    vendor_id, product_id = vendor["vendor_id"], vendor["products"][0]["product_id"]
    session = SessionStore().open(yaml_text=text)
    found = [w for w in session.validation["warnings"] if w["code"] == "W_INSTRUMENT_NO_BALANCE_CONTAINER"]
    assert found and all(f"Vendor '{vendor_id}' product '{product_id}'" in w["message"] for w in found)
    node = f"product:{vendor_id}/{product_id}"
    assert all(w["node_id"] == node and w["graph_view"] == "topology" and w["path"] is None for w in found)
    nodes = {n["id"] for n in session.analysis["graph"]["nodes"]}
    # Whatever the other warnings of that world name, a named node is one the graph draws.
    named = [w["node_id"] for w in session.validation["warnings"] if w["node_id"] is not None]
    assert node in named and set(named) <= nodes
    assert session.analysis["warnings"] == session.validation["warnings"]


def test_a_diagnostic_with_no_path_names_one_party_or_none() -> None:
    doc = yaml.safe_load(template_yaml(DEFAULT))
    vendors = doc["world"]["vendor_agents"]
    vendor, other = vendors[0], vendors[1]
    vendor_id, product_id = vendor["vendor_id"], vendor["products"][0]["product_id"]
    other_id, other_product = other["vendor_id"], other["products"][0]["product_id"]
    pop_id = doc["world"]["pops"][0]["pop_id"]
    assert len({vendor_id, product_id, other_id, other_product, pop_id}) == 5

    def named(message: Any, document: Any = doc) -> Any:
        node = wb_validation.named_party_node(message, document)
        hinted = wb_validation._with_party_hint(_pathless(message), document).to_dict()
        assert hinted["node_id"] == node and hinted["graph_view"] == ("topology" if node else None)
        assert hinted["path"] is None and hinted["section"] is None
        return node

    product_node = f"product:{vendor_id}/{product_id}"
    # One party: a Pop, a vendor, a product.
    assert named(f"Pop '{pop_id}' has no channel_links entry with known: true") == f"pop:{pop_id}"
    assert named(f"Vendor '{vendor_id}' is not operational") == f"vendor:{vendor_id}"
    assert named(f"product '{product_id}' has no balance_container_ref") == product_node
    # A product and the vendor that owns it: the product, in either order.
    assert named(f"Vendor '{vendor_id}' product '{product_id}' has no balance_container_ref") == product_node
    assert named(f"product '{product_id}' of vendor '{vendor_id}'") == product_node
    # A quoted text that is no party's id is not read; an id quoted twice is one party.
    assert named(f"Vendor '{vendor_id}' product '{product_id}': nothing credits 'some_container'") == product_node
    assert named(f"Pop '{pop_id}' and again '{pop_id}'") == f"pop:{pop_id}"
    # Two parties, a product and a vendor that does not own it, no party, no quote: none.
    for message in (
        f"Pop '{pop_id}' cannot reach product '{product_id}'",
        f"Vendor '{other_id}' product '{product_id}'",
        f"Vendor '{vendor_id}' and vendor '{other_id}'",
        f"products '{product_id}' and '{other_product}'",
        f"Vendor '{vendor_id}' products '{product_id}' and '{other_product}'",
        "intake_window_ms=5 is very low",
        "nothing credits 'some_container'",
        f"Pop {pop_id} is named without quotes",
        "", None, 7,
    ):
        assert named(message) is None, message

    # A path that names one location is the location: the message is not read then.
    for path in ("simulation.agent_method_order", "world.pops.0.pop_count",
                 f"world.pops[{pop_id}].pop_label"):
        given = wb_validation._with_party_hint(_pathless(f"Pop '{pop_id}' is wrong here", path=path), doc)
        assert given.node_id is None and given.graph_view is None
    # A path that names a list and no row of it names no location: the
    # message is read, and the path and its section stay.
    for path in ("world.pops[].pop_label", "world.pops[].product_links[].opening_balance",
                 "pipeline.pipeline_profiles[].posting_rules[].source_ledger_ref"):
        given = wb_validation._with_party_hint(_pathless(f"Pop '{pop_id}' is wrong here", path=path), doc)
        assert (given.node_id, given.graph_view, given.path) == (f"pop:{pop_id}", "topology", path)
        assert given.to_dict()["section"] == path.split(".")[0]
        none = wb_validation._with_party_hint(_pathless("nothing is named here", path=path), doc)
        assert none.node_id is None and none.graph_view is None
    # A target the diagnostic already carries stays.
    given = wb_validation._with_party_hint(
        _pathless(f"Pop '{pop_id}' spends nowhere", node_id="somewhere:else", graph_view="pipeline"), doc)
    assert (given.node_id, given.graph_view) == ("somewhere:else", "pipeline")

    # An id two parties carry names neither: the target could be the other one.
    twin = copy.deepcopy(doc)
    twin["world"]["vendor_agents"][1]["products"][0]["product_id"] = product_id
    assert named(f"product '{product_id}' has no balance_container_ref", twin) is None
    assert named(f"Vendor '{vendor_id}' product '{product_id}'", twin) is None
    twin = copy.deepcopy(doc)
    twin["world"]["pops"][0]["pop_id"] = vendor_id
    assert named(f"Pop '{vendor_id}' has no channel_links", twin) is None
    # An id the document does not hold names nothing.
    assert named("Pop 'pop_the_document_has_not' spends nowhere") is None


def test_an_id_that_holds_an_apostrophe_is_read_whole_and_no_part_of_it_as_another_id() -> None:
    """The quotes of a message are not paired. A Pop `o'brien` beside a
    vendor `o`: the warning about the Pop names the Pop, never the vendor."""
    doc = yaml.safe_load(template_yaml(DEFAULT))
    pop = doc["world"]["pops"][0]
    old_pop, pop["pop_id"] = pop["pop_id"], "o'brien"
    for vendor in doc["world"]["vendor_agents"]:
        for product in vendor["products"]:
            for row in product.get("deposit_opening_balances") or []:
                if row.get("holder_id") == old_pop:
                    row["holder_id"] = "o'brien"
    acquirer = next(v for v in doc["world"]["vendor_agents"]
                    if not any(p.get("balance_container_ref") for p in v["products"]))
    old_vendor, acquirer["vendor_id"] = acquirer["vendor_id"], "o"
    text = dump(doc)
    # The loader's own warning, on a world it accepts.
    session = SessionStore().open(yaml_text=_renamed_vendor(text, old_vendor, "o"))
    assert session.valid, session.validation["errors"]
    (warning,) = session.validation["warnings"]
    assert "Pop 'o'brien'" in warning["message"] and "channel's" in warning["message"]
    assert (warning["node_id"], warning["graph_view"]) == ("pop:o'brien", "topology")
    assert "vendor:o" in {n["id"] for n in session.analysis["graph"]["nodes"]}

    named = lambda message: wb_validation.named_party_node(message, session.doc)  # noqa: E731
    assert named("Vendor 'o' is not operational") == "vendor:o"
    assert named("Pop 'o'brien' has no channel_links") == "pop:o'brien"
    # A quote that touches a letter on its outer side is inside a longer text.
    assert named("Pop 'o'neill' is not in the document") is None
    assert named("the channel's 'o's and the Pop's") is None
    assert named("Pop 'o'brien' and vendor 'o'") is None          # two parties
    # Prose apostrophes beside a quoted id do not shift the reading.
    assert named("no channel's needs match Pop 'o'brien'; it's absorbed") == "pop:o'brien"
    assert named("the vendor's id is 'o', and that's all") == "vendor:o"


def _renamed_vendor(text: str, old: str, new: str) -> str:
    """The document text with one vendor id replaced wherever it is named."""
    doc = yaml.safe_load(text)

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            return {key: walk(value) for key, value in node.items()}
        if isinstance(node, list):
            return [walk(value) for value in node]
        return new if node == old else node

    return dump(walk(doc))


def test_c104_7_a_loader_error_whose_path_names_no_row_opens_the_party_it_names(client: TestClient) -> None:
    """Chapter 104 §Checks and criterion 7: "Open party shows the named
    party in World". The loader's `E_LINK_TARGET_MISSING` carries the path
    `world.pops[].product_links`, which names no Pop; its message does."""
    doc = yaml.safe_load(template_yaml(DEFAULT))
    pop = doc["world"]["pops"][0]
    pop["product_links"][-1]["product_id"] = "prod_the_world_has_not"
    text = dump(doc)
    node = f"pop:{pop['pop_id']}"
    session = SessionStore().open(yaml_text=text)
    for report in (session.validation, client.post("/validate", json={"yaml_text": text}).json()):
        (error,) = report["errors"]
        assert error["code"] == "E_LINK_TARGET_MISSING" and f"Pop '{pop['pop_id']}'" in error["message"]
        # The loader's path and its section are kept; the party is named beside them.
        assert error["path"] == "world.pops[].product_links" and error["section"] == "world"
        assert (error["node_id"], error["graph_view"]) == (node, "topology")
    # The analysis reports the loader's error the same way, in the viewer and in the session.
    for analysis in (session.analysis, client.post("/analyze", json={"yaml_text": text}).json()):
        found = [e for e in analysis["errors"] if e["code"] == "E_LINK_TARGET_MISSING"]
        assert found and all(e["node_id"] == node for e in found)
        assert node in {n["id"] for n in analysis["graph"]["nodes"]}


def test_the_row_a_path_without_an_index_means_replaces_the_party_its_message_names() -> None:
    """The one row `locate` finds is the exact location. The party the
    message names is the hint of a diagnostic no row is found for."""
    doc = fixture_doc()
    pop = doc["world"]["pops"][-1]
    pop["region_id"] = "region_nowhere"
    vendor_node = f"vendor:{doc['world']['vendor_agents'][0]['vendor_id']}"
    quoted_vendor = f"Vendor '{doc['world']['vendor_agents'][0]['vendor_id']}'"
    analysis = SessionStore().open(yaml_text=dump(fixture_doc())).analysis
    path = "world.pops[].region_id"

    def hinted(message: str) -> dict[str, Any]:
        """A loader diagnostic as the report gives it to a session."""
        given = wb_validation._with_party_hint(
            wb_validation.Diagnostic(code="E_REGION_NOT_FOUND", message=message, path=path), doc).to_dict()
        assert (given["node_id"], given["graph_view"]) == (vendor_node, "topology")
        return given

    # The message names a vendor, and quotes the value one row under the path holds.
    located = hinted(f"{quoted_vendor} is named beside the unknown region 'region_nowhere'")
    # No row holds a quoted value: the party stays, and no field is given.
    left = hinted(f"{quoted_vendor} is named beside a region that is not quoted")
    # A path with an index never replaces a node the diagnostic carries.
    indexed = {"code": "E_SOMETHING", "path": f"world.pops.{len(doc['world']['pops']) - 1}.region_id",
               "node_id": "somewhere:else", "graph_view": "pipeline", "message": "m"}
    diagnostic_targets.enrich({"errors": [located, left, indexed]}, analysis, doc)
    assert (located["node_id"], located["graph_view"]) == (f"pop:{pop['pop_id']}", "topology")
    assert located["field_path"] == f"world.pops[{pop['pop_id']}].region_id"
    assert left["node_id"] == vendor_node and "field_path" not in left
    assert (indexed["node_id"], indexed["graph_view"]) == ("somewhere:else", "pipeline")
    assert indexed["field_path"] == f"world.pops[{pop['pop_id']}].region_id"


@pytest.mark.parametrize("world", [
    None, [], "text", 3,
    {"vendor_agents": "text", "pops": 3},
    {"vendor_agents": [None, "v", 3, {}, {"vendor_id": None}, {"vendor_id": ["a"]},
                       {"vendor_id": "v_one", "products": "text"},
                       {"vendor_id": "v_two", "products": [None, 3, {}, {"product_id": {"a": 1}}]}],
     "pops": [None, "p", {}, {"pop_id": 3}, {"pop_id": ["a"]}]},
])
def test_a_malformed_document_names_no_party_and_does_not_raise(world: Any) -> None:
    for document in ({"world": world}, world):
        # Called directly: the hint itself would swallow a failure.
        assert wb_validation.named_party_node("Pop 'v_one' and 'v_two' and 'p' and 'a'", document) is None
        # What can be read of such a document is still read.
        one = wb_validation.named_party_node("Vendor 'v_one' is not operational", document)
        readable = (isinstance(document, dict) and isinstance(document.get("world"), dict)
                    and isinstance(document["world"].get("vendor_agents"), list))
        assert one == ("vendor:v_one" if readable else None)
