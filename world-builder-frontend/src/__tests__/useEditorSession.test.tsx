/* The session hook (spec 97 §Document model, §Session API): it holds what the
 * service answered. A preview leaves the session document unchanged; Confirm,
 * Undo and Redo replace validation, diagnostics and graph with those of the
 * new session state.
 */

import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useEditorSession } from "../hooks/useEditorSession";
import { captured, fakeService } from "./editorHarness";
import { findings, onlyFix, smallService } from "./previewFindingsHarness";

afterEach(() => {
  vi.restoreAllMocks();
});

const VENDOR_BATCH = captured.previewVendor().body.operations;

/** Run one hook action inside `act` and hand back what it resolved to. */
async function run<T>(work: () => Promise<T>): Promise<T> {
  let out!: T;
  await act(async () => {
    out = await work();
  });
  return out;
}

async function openBlank() {
  const service = fakeService();
  const hook = renderHook(() => useEditorSession());
  await act(async () => {
    await hook.result.current.open({ template: "blank_v3" });
  });
  return { service, hook };
}

describe("useEditorSession", () => {
  it("loads the templates on mount and attaches to no session when the process has none", async () => {
    const service = fakeService();
    const { result } = renderHook(() => useEditorSession());
    await waitFor(() => expect(result.current.templates).toEqual(captured.templates().body.templates));
    expect(service.callsTo("GET", "/session/current")).toHaveLength(1);
    expect(result.current.session).toBeNull();
  });

  it("adopts the draft the process already has open", async () => {
    const current = captured.applyVendor().body;
    fakeService({
      current,
      extra: (c) =>
        c.method === "GET" && c.path.endsWith("/operations") ? captured.catalog() : undefined,
    });
    const { result } = renderHook(() => useEditorSession());
    await waitFor(() => expect(result.current.session?.session_id).toBe(current.session_id));
    expect(result.current.session?.dirty).toBe(true);
    await waitFor(() => expect(result.current.catalog).not.toBeNull());
  });

  it("open: holds the session state and the catalog", async () => {
    const { service, hook } = await openBlank();
    const { session, catalog } = hook.result.current;
    expect(service.callsTo("POST", "/session/open")[0].body).toEqual({ template: "blank_v3" });
    expect(session?.revision).toBe(0);
    expect(session?.validation.valid).toBe(false);
    expect(session?.analysis.graph.nodes).toHaveLength(0);
    expect(catalog?.operations.length).toBeGreaterThan(0);
    expect(catalog?.helpers.on_reference).toEqual(["refuse", "rebind", "remove_dependents", "cascade"]);
    expect(hook.result.current.busy).toBe(false);
  });

  it("preview: the session document is unchanged until apply", async () => {
    const { hook } = await openBlank();
    const before = hook.result.current.session!;
    await act(async () => {
      await hook.result.current.preview(VENDOR_BATCH);
    });
    const preview = hook.result.current.currentPreview!;
    expect(preview.kind).toBe("proposed");
    if (preview.kind !== "proposed") return;
    expect(preview.body.analysis.graph.nodes).toHaveLength(3);
    // Same object: nothing about the session moved.
    expect(hook.result.current.session).toBe(before);
    expect(hook.result.current.session?.document.yaml_text).toBe(before.document.yaml_text);
    expect(hook.result.current.session?.undo_depth).toBe(0);
  });

  it("apply: validation, diagnostics and graph come from the new session state", async () => {
    const { service, hook } = await openBlank();
    await act(async () => {
      await hook.result.current.preview(VENDOR_BATCH);
    });
    const previewId = captured.previewVendor().body.preview_id;
    await act(async () => {
      await hook.result.current.apply();
    });
    expect(service.callsTo("POST", "/apply")[0].body).toEqual({ preview_id: previewId });
    const session = hook.result.current.session!;
    expect(hook.result.current.currentPreview).toBeNull();
    expect(session.revision).toBe(1);
    expect(session.dirty).toBe(true);
    expect(session.undo_depth).toBe(1);
    expect(session.undo_label).toBe("create_profile, create_vendor");
    expect(session.analysis.graph.nodes.map((n) => n.id)).toContain("vendor:vendor_1");
    expect(session.validation.errors.map((e) => e.code)).toEqual(["E_WORLD_MISSING_POP"]);
  });

  it("undo and redo walk the applied batch", async () => {
    const { hook } = await openBlank();
    await act(async () => {
      await hook.result.current.preview(VENDOR_BATCH);
    });
    await act(async () => {
      await hook.result.current.apply();
    });
    await act(async () => {
      await hook.result.current.undo();
    });
    expect(hook.result.current.session?.analysis.graph.nodes).toHaveLength(0);
    expect(hook.result.current.session?.undo_depth).toBe(0);
    expect(hook.result.current.session?.redo_depth).toBe(1);
    expect(hook.result.current.session?.document.yaml_text).toBe(
      captured.openBlank().body.document.yaml_text,
    );
    await act(async () => {
      await hook.result.current.redo();
    });
    expect(hook.result.current.session?.analysis.graph.nodes).toHaveLength(3);
    expect(hook.result.current.session?.redo_depth).toBe(0);
  });

  it("undo with nothing to undo reports the service's refusal", async () => {
    const { hook } = await openBlank();
    await act(async () => {
      await hook.result.current.undo();
    });
    expect(hook.result.current.error).toContain("no applied batch to undo");
    act(() => hook.result.current.clearError());
    expect(hook.result.current.error).toBeNull();
  });

  it("a refused batch becomes a refusal, and the session is unchanged", async () => {
    fakeService({ preview: () => captured.previewRefusedMissingField() });
    const hook = renderHook(() => useEditorSession());
    await act(async () => {
      await hook.result.current.open({ template: "blank_v3" });
    });
    const before = hook.result.current.session;
    await act(async () => {
      await hook.result.current.preview([{ op: "create_vendor", args: { vendor_id: "vendor_1" } }]);
    });
    const preview = hook.result.current.currentPreview!;
    expect(preview.kind).toBe("refused");
    if (preview.kind !== "refused") return;
    expect(preview.status).toBe(422);
    expect(preview.refusal?.reason).toBe("missing_required_field");
    expect(preview.operations[0].op).toBe("create_vendor");
    expect(hook.result.current.session).toBe(before);
    expect(hook.result.current.error).toBeNull();
    act(() => hook.result.current.cancelPreview());
    expect(hook.result.current.currentPreview).toBeNull();
  });

  it("a stale preview stays open, marked stale, and the session is unchanged", async () => {
    fakeService({
      extra: (c) => (c.path.endsWith("/apply") ? captured.applyStale() : undefined),
    });
    const hook = renderHook(() => useEditorSession());
    await act(async () => {
      await hook.result.current.open({ template: "blank_v3" });
    });
    await act(async () => {
      await hook.result.current.preview(VENDOR_BATCH);
    });
    await act(async () => {
      await hook.result.current.apply();
    });
    const preview = hook.result.current.currentPreview!;
    expect(preview.kind).toBe("proposed");
    if (preview.kind !== "proposed") return;
    expect(preview.stale).toContain("preview again");
    expect(hook.result.current.session?.revision).toBe(0);
  });

  it("saveDraft writes the draft and reads the dirty flag back", async () => {
    const { service, hook } = await openBlank();
    await act(async () => {
      await hook.result.current.preview(VENDOR_BATCH);
    });
    await act(async () => {
      await hook.result.current.apply();
    });
    expect(hook.result.current.session?.dirty).toBe(true);
    const saved = await run(() => hook.result.current.saveDraft("first steps"));
    expect(service.callsTo("POST", "/save")[0].body).toEqual({ label: "first steps" });
    expect(saved?.draft_id).toMatch(/^draft_/);
    // An invalid draft is saved like any other.
    expect(saved?.valid).toBe(false);
    expect(hook.result.current.session?.dirty).toBe(false);
    expect(hook.result.current.session?.label).toBe("first steps");
    expect(hook.result.current.session?.draft_id).toBe(saved?.draft_id);
  });

  it("listDrafts returns the listing with the valid flags", async () => {
    const { hook } = await openBlank();
    const listing = await run(() => hook.result.current.listDrafts());
    expect(listing?.drafts.length).toBeGreaterThan(0);
    expect(listing?.drafts[0].valid).toBe(false);
  });

  it("exportYaml is refused with the hard errors while the draft is invalid", async () => {
    const { hook } = await openBlank();
    const outcome = await run(() => hook.result.current.exportYaml());
    if (!outcome || outcome.ok) throw new Error("expected the export to be refused");
    expect(outcome.status).toBe(409);
    expect(outcome.reason).toBe("export_refused");
    expect(outcome.errors.map((e) => e.code)).toEqual(["E_WORLD_MISSING_VENDOR"]);
  });

  it("exportYaml returns the normalized YAML of a valid draft", async () => {
    fakeService();
    const hook = renderHook(() => useEditorSession());
    await act(async () => {
      await hook.result.current.open({ yaml_text: "config_version: v0\n" });
    });
    expect(hook.result.current.session?.validation.valid).toBe(true);
    const outcome = await run(() => hook.result.current.exportYaml());
    if (!outcome || !outcome.ok) throw new Error("expected the export to succeed");
    expect(outcome.result.normalized_yaml).toContain("config_version: v0");
  });

  it("close of a clean session closes it", async () => {
    const { service, hook } = await openBlank();
    const outcome = await run(() => hook.result.current.close());
    expect(outcome.closed).toBe(true);
    expect(hook.result.current.session).toBeNull();
    expect(service.closed).toHaveLength(1);
  });

  it("close of a dirty session asks; cancel keeps it, discard and save close it", async () => {
    const { service, hook } = await openBlank();
    await act(async () => {
      await hook.result.current.preview(VENDOR_BATCH);
    });
    await act(async () => {
      await hook.result.current.apply();
    });
    const asked = await run(() => hook.result.current.close());
    expect(asked).toMatchObject({
      closed: false,
      needsChoice: true,
      choices: ["save", "discard", "cancel"],
    });
    expect(hook.result.current.session).not.toBeNull();

    const cancelled = await run(() => hook.result.current.close("cancel"));
    expect(cancelled).toMatchObject({ closed: false, needsChoice: false });
    expect(hook.result.current.session).not.toBeNull();
    expect(service.closed).toHaveLength(0);

    const saved = await run(() => hook.result.current.close("save"));
    expect(saved.closed).toBe(true);
    expect(saved.saved?.draft_id).toMatch(/^draft_/);
    expect(service.closed).toEqual([
      { sessionId: captured.openBlank().body.session_id, onDirty: "save" },
    ]);
    expect(hook.result.current.session).toBeNull();
    expect(hook.result.current.catalog).toBeNull();
  });

  it("showPreview adopts a preview another origin proposed", async () => {
    const { hook } = await openBlank();
    const body = { ...captured.previewVendor().body, origin: "assistant" };
    let shown = false;
    act(() => {
      shown = hook.result.current.showPreview(body);
    });
    expect(shown).toBe(true);
    const preview = hook.result.current.currentPreview!;
    expect(preview.kind).toBe("proposed");
    expect(preview.operations).toEqual(body.operations);
  });

  it("showPreview does not replace a preview that is open, also one that arrived in the same turn", async () => {
    const { hook } = await openBlank();
    const proposal = { ...captured.previewVendor().body, origin: "assistant", preview_id: "prev_of_the_assistant" };
    let shown = true;
    // The page's own preview and the proposal arrive before any render.
    await act(async () => {
      await hook.result.current.preview(VENDOR_BATCH);
      shown = hook.result.current.showPreview(proposal);
    });
    expect(shown).toBe(false);
    const open = hook.result.current.currentPreview!;
    if (open.kind !== "proposed") throw new Error("no proposed preview");
    expect(open.body.preview_id).toBe(captured.previewVendor().body.preview_id);
    expect(open.operations).toBe(VENDOR_BATCH);
    // Once the author closed it, the proposal can be shown.
    act(() => hook.result.current.cancelPreview());
    act(() => {
      shown = hook.result.current.showPreview(proposal);
    });
    expect(shown).toBe(true);
    const next = hook.result.current.currentPreview!;
    if (next.kind !== "proposed") throw new Error("no proposed preview");
    expect(next.body.preview_id).toBe("prev_of_the_assistant");
  });

  it("a failed open reports the error and holds no session", async () => {
    fakeService();
    const hook = renderHook(() => useEditorSession());
    await act(async () => {
      await hook.result.current.open({ template: "no_such_template" });
    });
    expect(hook.result.current.session).toBeNull();
    expect(hook.result.current.error).toContain("not a template");
  });
});

// Spec 97 §Companion fixes: "The author accepts a fix by adding its operations
// to the same batch and previewing again. The editor never applies a fix
// unasked." The service here answers with the flows captured on the small
// world (fixtures/capture_preview_findings.py).
describe("useEditorSession: companion fixes", () => {
  /** The page attached to the draft an MCP host opened and proposed on. */
  async function attached() {
    const service = smallService();
    const hook = renderHook(() => useEditorSession());
    await waitFor(() => expect(hook.result.current.session?.session_id).toBe(service.sessionId));
    await waitFor(() => expect(hook.result.current.catalog).not.toBeNull());
    return { service, hook };
  }

  const UNBANK = findings.unbank().body.operations;
  const FIX = onlyFix(findings.unbank().body);

  it("passes both lists of a preview through, whoever made it", async () => {
    const { hook } = await attached();
    const own = await run(() => hook.result.current.preview(UNBANK));
    expect(own?.kind).toBe("proposed");
    if (own?.kind !== "proposed") return;
    expect(own.body.companion_fixes).toEqual(findings.unbank().body.companion_fixes);
    expect(own.body.route_mismatches).toEqual([]);

    const byHost = await run(() =>
      hook.result.current.openPendingPreview(findings.mcpKiosk().body.preview_id),
    );
    expect(byHost?.kind).toBe("proposed");
    if (byHost?.kind !== "proposed") return;
    expect(byHost.body.origin).toBe("mcp");
    expect(byHost.body.route_mismatches).toEqual(findings.mcpKiosk().body.route_mismatches);
    expect(byHost.body.route_mismatches).toHaveLength(1);
  });

  it("sends nothing for a fix the author did not accept", async () => {
    const { service, hook } = await attached();
    await run(() => hook.result.current.preview(UNBANK));
    expect(service.previewed()).toEqual([UNBANK]);
    // The fix is offered and nothing else happened: no second preview, no apply.
    act(() => hook.result.current.cancelPreview());
    expect(service.previewed()).toEqual([UNBANK]);
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(hook.result.current.session?.revision).toBe(findings.current().body.revision);
    expect(service.unanswered).toEqual([]);
  });

  it("accepting a fix sends one preview of the batch followed by the fix's operations, and that preview replaces the open one", async () => {
    const { service, hook } = await attached();
    await run(() => hook.result.current.preview(UNBANK));
    const next = await run(() => hook.result.current.acceptCompanionFix(FIX));

    expect(service.previewed()).toEqual([UNBANK, [...UNBANK, ...FIX.operations]]);
    expect(next?.kind).toBe("proposed");
    const open = hook.result.current.currentPreview;
    expect(open).toBe(next);
    if (open?.kind !== "proposed") throw new Error("no proposed preview");
    expect(open.body.preview_id).toBe(findings.unbankFixed().body.preview_id);
    expect(open.operations).toEqual([...UNBANK, ...FIX.operations]);
    expect(open.acceptedFixes).toEqual([FIX]);
    // The condition is gone, so the fix is, and the diagnostics are the new ones.
    expect(open.body.companion_fixes).toEqual([]);
    expect(open.body.validation.valid).toBe(true);
    // Nothing was applied: the draft is the one that was open.
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(hook.result.current.session?.revision).toBe(findings.current().body.revision);
    expect(service.unanswered).toEqual([]);
  });

  it("Confirm then applies the batch with the fix as one batch, and one undo takes it back", async () => {
    const { service, hook } = await attached();
    await run(() => hook.result.current.preview(UNBANK));
    await run(() => hook.result.current.acceptCompanionFix(FIX));
    const state = await run(() => hook.result.current.apply());

    const applied = service.callsTo("POST", "/apply");
    expect(applied).toHaveLength(1);
    expect(applied[0].body).toEqual({ preview_id: findings.unbankFixed().body.preview_id });
    expect(state?.applied_operations).toEqual([...UNBANK, ...FIX.operations]);
    expect(state?.undo_depth).toBe(1);
    expect(state?.validation.valid).toBe(true);
    expect(hook.result.current.currentPreview).toBeNull();

    const undone = await run(() => hook.result.current.undo());
    expect(service.callsTo("POST", "/undo")).toHaveLength(1);
    expect(undone?.undo_depth).toBe(0);
    expect(undone?.document.yaml_text).toBe(findings.current().body.document.yaml_text);
    expect(service.unanswered).toEqual([]);
  });

  it("a proposal of an MCP host or of the assistant takes a fix the same way: its batch, then the fix", async () => {
    const { service, hook } = await attached();
    const byHost = findings.mcpUnbank().body;
    await run(() => hook.result.current.openPendingPreview(byHost.preview_id));
    await run(() => hook.result.current.acceptCompanionFix(onlyFix(byHost)));
    expect(service.previewed()).toEqual([[...byHost.operations, ...onlyFix(byHost).operations]]);
    // The batch is the page's now; Confirm applies this preview, not the host's.
    let open = hook.result.current.currentPreview;
    if (open?.kind !== "proposed") throw new Error("no proposed preview");
    expect(open.body.origin).toBe("ui");
    expect(open.body.preview_id).not.toBe(byHost.preview_id);
    act(() => hook.result.current.cancelPreview());

    const byAssistant = findings.assistantKiosk().body.preview!;
    act(() => hook.result.current.showPreview(byAssistant));
    await run(() => hook.result.current.acceptCompanionFix(onlyFix(byAssistant)));
    expect(service.previewed()[1]).toEqual([
      ...byAssistant.operations,
      ...onlyFix(byAssistant).operations,
    ]);
    open = hook.result.current.currentPreview;
    if (open?.kind !== "proposed") throw new Error("no proposed preview");
    // The fix is gone; the route mismatch of the batch is still reported.
    expect(open.body.companion_fixes).toEqual([]);
    expect(open.body.route_mismatches).toEqual(byAssistant.route_mismatches);
    expect(open.body.validation.valid).toBe(true);
    expect(service.unanswered).toEqual([]);
  });

  it("takes only a fix the open preview offers", async () => {
    const { service, hook } = await attached();
    // No preview is open.
    expect(await run(() => hook.result.current.acceptCompanionFix(FIX))).toBeNull();
    // A preview is open, and the fix is another preview's.
    await run(() => hook.result.current.preview(UNBANK));
    const foreign = onlyFix(findings.secondProduct().body);
    expect(await run(() => hook.result.current.acceptCompanionFix(foreign))).toBeNull();
    expect(service.previewed()).toEqual([UNBANK]);
    const open = hook.result.current.currentPreview;
    expect(open?.kind === "proposed" && open.body.preview_id).toBe(findings.unbank().body.preview_id);
  });

  it("keeps the open preview, with the reason, when the batch with the fix is refused", async () => {
    const refusal = captured.previewRefusedMissingField();
    let refuse = false;
    const service = smallService({
      extra: (c) => (refuse && c.method === "POST" && c.path.endsWith("/preview") ? refusal : undefined),
    });
    const hook = renderHook(() => useEditorSession());
    await waitFor(() => expect(hook.result.current.session?.session_id).toBe(service.sessionId));
    await run(() => hook.result.current.preview(UNBANK));
    refuse = true;
    const next = await run(() => hook.result.current.acceptCompanionFix(FIX));

    expect(next).toBeNull();
    const open = hook.result.current.currentPreview;
    if (open?.kind !== "proposed") throw new Error("the open preview was replaced");
    expect(open.body.preview_id).toBe(findings.unbank().body.preview_id);
    expect(open.operations).toEqual(UNBANK);
    expect(open.acceptedFixes).toBeUndefined();
    expect(open.error).toContain(FIX.code);
    expect(open.error).toContain(refusal.body.message);
    // A sentence about the fix, named by the code it repairs.
    expect(open.error).toBe(
      `The fix for ${FIX.code} was not added to the batch: ${refusal.body.message}`,
    );
  });

  it("an optional change that cannot be added is named as one: it repairs no code", async () => {
    // ADR-0012 decision 34: an entry of `companion_fixes[]` may be an offer,
    // with `kind: "offer"` and `code: null`.
    const refusal = captured.previewRefusedMissingField();
    let refuse = false;
    const OFFER = {
      fix_id: "load_funding_trigger:rail_profile/fee_rail_extra",
      kind: "offer" as const,
      code: null,
      text: "fee_rail_extra does not accrue on a banked load until Load-Funding is added.",
      operations: [{ op: "update_fee", args: { fee_id: "fee_rail_extra" } }],
    };
    const offered = findings.unbank();
    offered.body.companion_fixes = [OFFER] as unknown as typeof offered.body.companion_fixes;
    const service = smallService({
      extra: (c) => {
        if (c.method !== "POST" || !c.path.endsWith("/preview")) return undefined;
        return refuse ? refusal : offered;
      },
    });
    const hook = renderHook(() => useEditorSession());
    await waitFor(() => expect(hook.result.current.session?.session_id).toBe(service.sessionId));
    await run(() => hook.result.current.preview(UNBANK));
    refuse = true;
    const next = await run(() =>
      hook.result.current.acceptCompanionFix(OFFER as unknown as typeof FIX),
    );

    expect(next).toBeNull();
    const open = hook.result.current.currentPreview;
    if (open?.kind !== "proposed") throw new Error("the open preview was replaced");
    expect(open.error).toBe(
      `The optional change was not added to the batch: ${refusal.body.message}`,
    );
    expect(open.error).not.toContain("null");
  });
});
