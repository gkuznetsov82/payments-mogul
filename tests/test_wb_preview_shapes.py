"""World Builder editor: the shapes a preview records (handoff 105 delivery
item 9; spec 97 §Companion fixes, spec 101 §Editor tools; ADR-0012 decisions
34 and 38).

- A preview note carries `kind`, `message` and `operation`: the operation
  that wrote it, and for a note written from a check deferred to the end of
  the batch the operation that deferred it. It also carries `from_kit`: the
  kit that operation ran in, else null. This holds on every path a note is
  written: in an operation, in a kit, in a primitive a kit applies, and in a
  deferred check of each. Every note goes through `OpContext.note`.
- The same notes reach an MCP host (`preview_operations`) and the model of
  the in-app assistant, each with the three keys.
- `companion_fixes[]` entries carry `kind`, and `withheld_fixes[]` is on
  every successful preview body of the session, the REST route, the MCP tool
  and the assistant's preview tool.

`tests/test_world_builder_editor.py` holds the note shape for a preview of
every operation of the catalog on the default world
(`test_c02_every_operation_previews_or_is_refused_on_the_default_world`).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from engine.world_builder import assistant as assistant_mod
from engine.world_builder.editor import registry
from engine.world_builder.editor.session import SessionStore
from engine.world_builder.mcp.tools import ToolHost
from engine.world_builder.service import app

ROOT = Path(__file__).resolve().parents[1]
ENGINE_WB = ROOT / "engine" / "world_builder"
DEFAULT = "prototype_v3_runtime_example"

NOTE_KEYS = ("kind", "message", "operation")


def op(name: str, **args: Any) -> dict[str, Any]:
    return {"op": name, "args": args}


@pytest.fixture()
def sessions() -> SessionStore:
    return SessionStore()


def held(note: dict[str, Any]) -> dict[str, Any]:
    """A note in the recorded shape."""
    for key in NOTE_KEYS:
        assert isinstance(note.get(key), str) and note[key].strip(), note
    assert "from_kit" in note and (note["from_kit"] is None or isinstance(note["from_kit"], str)), note
    return note


# ----------------------------------------------- every path a note is written


@pytest.fixture()
def probes(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Three operations that only write notes: a primitive that notes in its
    handler and from a deferred check, a kit that does the same and applies
    the primitive, and a kit that applies that kit."""
    registry.all_specs()

    def primitive(ctx: registry.OpContext, args: dict[str, Any]) -> None:
        ctx.note("probe", "in the handler", where="handler")
        ctx.defer(lambda doc: ctx.note("probe", "in a deferred check", where="deferred"))

    def kit(ctx: registry.OpContext, args: dict[str, Any]) -> None:
        ctx.note("probe", "in the kit", where="kit")
        ctx.apply("probe_note", {})
        ctx.defer(lambda doc: ctx.note("probe", "in a deferred check of the kit", where="kit-deferred"))
        # A caller that passes no operation of its own still leaves one.
        ctx.note("probe", "named by the caller as nothing", where="kit-none", operation=None)

    def outer(ctx: registry.OpContext, args: dict[str, Any]) -> None:
        ctx.apply("probe_kit", {})

    for name, handler, is_kit in (("probe_note", primitive, False), ("probe_kit", kit, True),
                                  ("probe_outer_kit", outer, True)):
        monkeypatch.setitem(registry._REGISTRY, name, registry.OperationSpec(
            name=name, group="kits" if is_kit else "document", summary="", params={}, required=(),
            companions=(), codes=(), handler=handler, kit=is_kit))
    yield


def _written(notes: list[dict[str, Any]]) -> list[tuple[str, str, Any]]:
    return [(held(n)["where"], n["operation"], n["from_kit"]) for n in notes if n["kind"] == "probe"]


def test_a_note_names_its_operation_in_an_operation_and_in_its_deferred_check(sessions, probes):
    session = sessions.open(template=DEFAULT)
    body = session.preview([op("probe_note")])
    assert _written(body["notes"]) == [
        ("handler", "probe_note", None),
        # Written after the last operation of the batch, named for the one that deferred it.
        ("deferred", "probe_note", None),
    ]


def test_a_note_names_its_operation_and_its_kit_in_a_kit_and_in_its_deferred_checks(sessions, probes):
    session = sessions.open(template=DEFAULT)
    body = session.preview([op("probe_kit")])
    assert _written(body["notes"]) == [
        ("kit", "probe_kit", "probe_kit"),
        ("handler", "probe_note", "probe_kit"),
        ("kit-none", "probe_kit", "probe_kit"),
        ("deferred", "probe_note", "probe_kit"),
        ("kit-deferred", "probe_kit", "probe_kit"),
    ]


def test_a_note_of_a_kit_inside_a_kit_and_of_a_batch_of_several(sessions, probes):
    session = sessions.open(template=DEFAULT)
    body = session.preview([op("probe_note"), op("probe_outer_kit"), op("probe_note")])
    written = _written(body["notes"])
    assert len(written) == 2 + 5 + 2
    assert {(operation, kit) for _, operation, kit in written} == {
        ("probe_note", None), ("probe_kit", "probe_kit"), ("probe_note", "probe_kit")}
    # A deferred check that runs after another operation's does not take its name.
    assert [w for w in written if w[0] == "deferred"] == [
        ("deferred", "probe_note", None), ("deferred", "probe_note", "probe_kit"),
        ("deferred", "probe_note", None)]
    # The context is as it was once the batch is over: nothing is left running.
    ctx = registry.run_batch(session.doc, [op("probe_kit")])
    assert ctx._current_op is None and ctx.in_kit is None


def test_a_refused_deferred_check_leaves_no_operation_running(sessions, probes, monkeypatch):
    from engine.world_builder.editor.errors import EditorError, OperationError

    def refusing(ctx: registry.OpContext, args: dict[str, Any]) -> None:
        def check(doc: dict[str, Any]) -> None:
            raise OperationError("probe_refused", "the deferred check refuses")
        ctx.defer(check)

    monkeypatch.setitem(registry._REGISTRY, "probe_refuse", registry.OperationSpec(
        name="probe_refuse", group="document", summary="", params={}, required=(), companions=(),
        codes=(), handler=refusing, kit=False))
    session = sessions.open(template=DEFAULT)
    with pytest.raises(EditorError) as refused:
        session.preview([op("probe_kit"), op("probe_refuse")])
    refusal = refused.value.extra["refusal"]
    assert refusal["reason"] == "probe_refused" and refusal["operation"] == "probe_refuse"
    assert refusal["from_kit"] is None and refusal["index"] == 1


def test_every_note_of_the_editor_is_written_through_the_context():
    """Nothing under `engine/world_builder` fills `notes` but `OpContext.note`,
    so no note can miss the keys it sets."""
    writers: list[str] = []
    for path in sorted(ENGINE_WB.rglob("*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if re.search(r"\bnotes\s*(\.append|\.extend|\.insert|\+=|\[.*\]\s*=)", line):
                writers.append(f"{path.relative_to(ROOT)}:{number}")
    assert len(writers) == 1 and writers[0].startswith("engine/world_builder/editor/registry.py:"), writers


# ------------------------------------------------ notes of real operations

RAIL_PROFILE = "funding_rail_pipeline"
POP = "pop_main"

#: Batches of the default world that write notes on each kind of path.
NOTED = {
    # A primitive.
    "pricing": ([op("set_fee_price", pipeline_profile_id=RAIL_PROFILE, fee_id="fee_funding_rail_load",
                    amount_percentage=0.002)], {("pricing", "set_fee_price", None)}),
    # A check deferred to the end of the batch.
    "deferred": ([op("set_role_binding", vendor_id="vendor_alpha", product_id="prod_prepaid_alpha",
                     role="a_partner", selector={"product_id": "prod_not_there"}),
                  op("update_vendor", vendor_id="vendor_beta", vendor_label="Beta Cards")],
                 {("role_target_missing", "set_role_binding", None)}),
}


@pytest.mark.parametrize("name", sorted(NOTED))
def test_the_notes_of_real_operations_carry_kind_message_and_operation(sessions, name):
    batch, expected = NOTED[name]
    body = sessions.open(template=DEFAULT).preview(batch)
    assert body["notes"], name
    found = {(held(n)["kind"], n["operation"], n["from_kit"]) for n in body["notes"]}
    assert expected <= found, found


def _unbanked(store: SessionStore) -> tuple[Any, dict[str, Any]]:
    """The default world with its Pop unbanked (the debtor fix accepted)."""
    session = store.open(template=DEFAULT)
    bank = dict(session.doc["world"]["pops"][0]["own_funds"]["custodian_product"])
    unbank = [op("unbind_pop_custodian", pop_id=POP)]
    fix = session.preview(unbank)["companion_fixes"][0]
    body = session.preview(unbank + fix["operations"])
    assert body["valid"] is True
    session.apply(body["preview_id"])
    return session, bank


def test_the_notes_of_a_kit_name_the_primitive_or_the_kit_and_the_kit(sessions):
    session, bank = _unbanked(sessions)
    body = session.preview([op("kit_bank_pop", pop_id=POP, custodian_product=bank, cash_share=0.2)])
    assert body["valid"] is True
    found = {(held(n)["kind"], n["operation"], n["from_kit"]) for n in body["notes"]}
    # The kit's own note, and the note of a primitive the kit applied.
    assert ("load_debtor_switched", "kit_bank_pop", "kit_bank_pop") in found
    assert ("pricing", "set_demand_parties", "kit_bank_pop") in found
    assert {kit for _, _, kit in found} == {"kit_bank_pop"}


# ------------------------------------------- the same shapes for every reader


def test_an_mcp_host_and_the_assistant_read_each_note_with_its_three_keys(sessions):
    session, bank = _unbanked(sessions)
    batch = [op("kit_bank_pop", pop_id=POP, custodian_product=bank, cash_share=0.2)]
    whole = session.preview(batch)

    host = ToolHost(sessions)
    preview, is_error = host.call("preview_operations", {"session_id": session.session_id,
                                                         "operations": batch})
    assert not is_error, preview
    assert preview["notes"] == whole["notes"] and preview["notes"]
    for note in preview["notes"]:
        held(note)

    proposals: list[dict[str, Any]] = []
    told = assistant_mod.run_tool(session, "preview_operations",
                                  assistant_mod._dumps({"operations": batch}), proposals)
    assert told["ok"] is True and len(told["notes"]) == len(whole["notes"])
    for note, full in zip(told["notes"], whole["notes"]):
        assert note == {key: full[key] for key in NOTE_KEYS}


def test_every_reader_of_a_preview_gets_kinds_and_the_withheld_fixes(sessions):
    """The session body, the REST route, the MCP tool and the assistant's
    preview tool: `withheld_fixes` is there (empty when nothing is withheld)
    and every companion entry has a kind."""
    batch = [
        op("create_profile", pipeline_profile_id="second_pipeline"),
        op("create_product", vendor_id="vendor_alpha", product_id="prod_alpha_second",
           product_label="Second", product_class="SinkProduct", pipeline_profile_id="second_pipeline"),
    ]
    plain = [op("update_vendor", vendor_id="vendor_alpha", vendor_label="Alpha Cards")]
    session = sessions.open(template=DEFAULT)
    host = ToolHost(sessions)
    client = TestClient(app)
    rest_id = client.post("/session/open", json={"template": DEFAULT}).json()["session_id"]

    def readers(operations: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        mcp, is_error = host.call("preview_operations", {"session_id": session.session_id,
                                                         "operations": operations})
        assert not is_error, mcp
        return {
            "session": session.preview(operations),
            "rest": client.post(f"/session/{rest_id}/preview", json={"operations": operations}).json(),
            "mcp": mcp,
            "assistant": assistant_mod.run_tool(session, "preview_operations",
                                                assistant_mod._dumps({"operations": operations}), []),
        }

    try:
        for reader, body in readers(batch).items():
            assert body["ok"] is True, reader
            assert [entry["kind"] for entry in body["companion_fixes"]] == ["fix"], reader
            assert body["withheld_fixes"] == [], reader
        for reader, body in readers(plain).items():
            assert body["companion_fixes"] == [] and body["withheld_fixes"] == [], reader
    finally:
        client.post(f"/session/{rest_id}/close", json={"on_dirty": "discard"})
