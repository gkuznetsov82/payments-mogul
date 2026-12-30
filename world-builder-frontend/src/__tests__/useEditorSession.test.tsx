/* The session hook (spec 97 §Document model, §Session API): it holds what the
 * service answered. A preview leaves the session document unchanged; Confirm,
 * Undo and Redo replace validation, diagnostics and graph with those of the
 * new session state.
 */

import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useEditorSession } from "../hooks/useEditorSession";
import { captured, fakeService } from "./editorHarness";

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
    act(() => hook.result.current.showPreview(body));
    const preview = hook.result.current.currentPreview!;
    expect(preview.kind).toBe("proposed");
    expect(preview.operations).toEqual(body.operations);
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
