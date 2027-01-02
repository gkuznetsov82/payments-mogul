/* The editor client (spec 97 §Session API): one function per route, and a
 * structured refusal for every non-2xx answer. Payloads are the service's own
 * (captured in fixtures/editorPayloads.json). The inspect route has its own
 * client (lib/inspectApi.ts), tested in EntityPanel.test.tsx.
 */

import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiRefusal, editorApi, isApiRefusal } from "../lib/editorApi";
import { captured, installFetch, respond } from "./editorHarness";
import { findings } from "./previewFindingsHarness";

afterEach(() => {
  vi.restoreAllMocks();
});

async function refusalOf(work: Promise<unknown>): Promise<ApiRefusal> {
  try {
    await work;
  } catch (exc) {
    if (isApiRefusal(exc)) return exc;
    throw exc;
  }
  throw new Error("expected a refusal");
}

describe("editorApi", () => {
  it("opens a session from a template and returns the session state", async () => {
    const { calls } = installFetch((c) =>
      c.path === "/session/open" ? captured.openBlank() : undefined,
    );
    const state = await editorApi.openSession({ template: "blank_v3" });
    expect(calls[0]).toMatchObject({
      method: "POST",
      path: "/session/open",
      body: { template: "blank_v3" },
    });
    expect(state.session_id).toMatch(/^sess_/);
    expect(state.validation.valid).toBe(false);
    expect(state.validation.errors[0].code).toBe("E_WORLD_MISSING_VENDOR");
    expect(state.document.yaml_text).toContain("pipeline_schema_version: v3_runtime");
  });

  it("sends the batch to preview and the preview id to apply", async () => {
    const { calls } = installFetch((c) => {
      if (c.path.endsWith("/preview")) return captured.previewVendor();
      if (c.path.endsWith("/apply")) return captured.applyVendor();
      return undefined;
    });
    const batch = [{ op: "create_profile", args: { pipeline_profile_id: "profile_1" } }];
    const preview = await editorApi.preview("sess_1", batch);
    expect(calls[0]).toMatchObject({
      method: "POST",
      path: "/session/sess_1/preview",
      body: { operations: batch },
    });
    expect(preview.diff.length).toBeGreaterThan(0);
    const state = await editorApi.apply("sess_1", preview.preview_id);
    expect(calls[1]).toMatchObject({
      method: "POST",
      path: "/session/sess_1/apply",
      body: { preview_id: preview.preview_id },
    });
    expect(state.undo_depth).toBe(1);
  });

  it("returns the route mismatches and companion fixes of a preview as the service sent them", async () => {
    const made = findings.both();
    const pending = findings.mcpKiosk();
    installFetch((c) => {
      if (c.method === "POST" && c.path.endsWith("/preview")) return made;
      if (c.method === "GET" && c.path.includes("/preview/")) return pending;
      return undefined;
    });
    // A preview this page asks for.
    const preview = await editorApi.preview("sess_1", made.body.operations);
    expect(preview.route_mismatches).toEqual(findings.both().body.route_mismatches);
    expect(preview.companion_fixes).toEqual(findings.both().body.companion_fixes);
    expect(preview.route_mismatches).toHaveLength(2);
    expect(Object.keys(preview.route_mismatches[0]).sort()).toEqual([
      "arriving_ids",
      "channel",
      "consequence",
      "direction",
      "instrument",
      "message",
      "pipeline_profile_id",
      "posted_ids",
      "text",
    ]);
    expect(preview.companion_fixes).toHaveLength(1);
    expect(Object.keys(preview.companion_fixes[0]).sort()).toEqual([
      "code",
      "fix_id",
      "kind",
      "operations",
      "text",
    ]);
    expect(preview.companion_fixes[0].kind).toBe("fix");
    // The list of fixes that are not offered comes with every preview.
    expect(preview.withheld_fixes).toEqual([]);
    // A preview an MCP host made, read by id.
    const byHost = await editorApi.getPreview("sess_1", pending.body.preview_id);
    expect(byHost.origin).toBe("mcp");
    expect(byHost.route_mismatches).toEqual(findings.mcpKiosk().body.route_mismatches);
    expect(byHost.companion_fixes).toEqual([]);
    expect(byHost.withheld_fixes).toEqual([]);

    // An optional change and a fix that is not offered, as the service sent them.
    const offered = findings.offerBank();
    const withheld = findings.withheldSecondProduct();
    installFetch((c) => {
      if (c.method !== "POST" || !c.path.endsWith("/preview")) return undefined;
      return JSON.stringify(c.body?.operations) === JSON.stringify(offered.body.operations) ? offered : withheld;
    });
    const withOffer = await editorApi.preview("sess_1", offered.body.operations);
    expect(withOffer.companion_fixes.map((entry) => [entry.kind, entry.code === null])).toEqual([
      ["fix", false],
      ["offer", true],
    ]);
    expect(withOffer.companion_fixes).toEqual(findings.offerBank().body.companion_fixes);
    const withWithheld = await editorApi.preview("sess_1", withheld.body.operations);
    expect(withWithheld.withheld_fixes).toEqual(findings.withheldSecondProduct().body.withheld_fixes);
    expect(Object.keys(withWithheld.withheld_fixes[0]).sort()).toEqual(["code", "reason", "text"]);
  });

  it("uses the route of each call", async () => {
    const { calls } = installFetch(() => ({ status: 200, body: { ok: true } }));
    await editorApi.getSession("s");
    await editorApi.currentSession();
    await editorApi.getPreview("s", "prev_1");
    await editorApi.confirmToken("s", "prev_1");
    await editorApi.undo("s");
    await editorApi.redo("s");
    await editorApi.operations("s");
    await editorApi.operations();
    await editorApi.save("s", "my label");
    await editorApi.save("s");
    await editorApi.drafts();
    await editorApi.templates();
    await editorApi.exportYaml("s");
    await editorApi.close("s");
    await editorApi.close("s", "discard");
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
      "GET /session/s",
      "GET /session/current",
      "GET /session/s/preview/prev_1",
      "POST /session/s/confirm-token",
      "POST /session/s/undo",
      "POST /session/s/redo",
      "GET /session/s/operations",
      "GET /operations",
      "POST /session/s/save",
      "POST /session/s/save",
      "GET /drafts",
      "GET /templates",
      "POST /session/s/export",
      "POST /session/s/close",
      "POST /session/s/close",
    ]);
    expect(calls[3].body).toEqual({ preview_id: "prev_1" });
    expect(calls[8].body).toEqual({ label: "my label" });
    expect(calls[9].body).toEqual({});
    expect(calls[13].body).toEqual({});
    expect(calls[14].body).toEqual({ on_dirty: "discard" });
  });

  it("has no client of the inspect route: lib/inspectApi.ts is the one the page reads through", () => {
    expect(Object.keys(editorApi)).not.toContain("inspect");
  });

  it("parses a refused operation (HTTP 422) into ApiRefusal with the refusal", async () => {
    installFetch(() => captured.previewRefusedMissingField());
    const refusal = await refusalOf(editorApi.preview("s", [{ op: "create_vendor", args: {} }]));
    expect(refusal).toBeInstanceOf(ApiRefusal);
    expect(refusal.status).toBe(422);
    expect(refusal.reason).toBe("operation_refused");
    expect(refusal.refusal?.reason).toBe("missing_required_field");
    expect(refusal.refusal?.operation).toBe("create_vendor");
    expect(refusal.refusal?.index).toBe(0);
    expect(refusal.refusal?.details.missing).toEqual(["pipeline_profile_id"]);
    expect(refusal.refusal?.details.companion).toBe("create_profile");
    expect(refusal.message).toContain("missing pipeline_profile_id");
  });

  it("parses the remaining references of a refused delete", async () => {
    installFetch(() => captured.previewDeleteVendorRefused());
    const refusal = await refusalOf(
      editorApi.preview("s", [{ op: "delete_vendor", args: { vendor_id: "vendor_merchants_row" } }]),
    );
    expect(refusal.refusal?.reason).toBe("references_remain");
    const references = refusal.refusal?.details.references as { path: string }[];
    expect(references).toHaveLength(1);
    expect(references[0].path).toContain("channel_links");
  });

  it("parses a stale preview (409), a refused export (409) and a dirty close (409)", async () => {
    installFetch((c) => {
      if (c.path.endsWith("/apply")) return captured.applyStale();
      if (c.path.endsWith("/export")) return captured.exportRefused();
      if (c.path.endsWith("/close")) return captured.closeDirty();
      return undefined;
    });
    const stale = await refusalOf(editorApi.apply("s", "prev_x"));
    expect(stale.status).toBe(409);
    expect(stale.reason).toBe("stale_preview");

    const exported = await refusalOf(editorApi.exportYaml("s"));
    expect(exported.status).toBe(409);
    expect(exported.reason).toBe("export_refused");
    expect(exported.body?.errors?.map((e) => e.code)).toEqual(["E_WORLD_MISSING_VENDOR"]);

    const close = await refusalOf(editorApi.close("s"));
    expect(close.reason).toBe("unsaved_changes");
    expect(close.body?.choices).toEqual(["save", "discard", "cancel"]);
  });

  it("carries the status when the body is not JSON", async () => {
    globalThis.fetch = vi.fn(() =>
      Promise.resolve(respond(502, "Bad Gateway")),
    ) as unknown as typeof fetch;
    const refusal = await refusalOf(editorApi.drafts());
    expect(refusal.status).toBe(502);
    expect(refusal.body).toBeNull();
    expect(refusal.reason).toBeNull();
    expect(refusal.message).toContain("502");
  });

  it("carries a FastAPI 404 body without a reason", async () => {
    installFetch(() => undefined);
    const refusal = await refusalOf(editorApi.assistantStatus("s"));
    expect(refusal.status).toBe(404);
    expect(refusal.reason).toBeNull();
    expect(refusal.body).toEqual({ detail: "Not Found" });
  });
});
