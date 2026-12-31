/* The two captured files the editor and the assistant tests replay
 * (fixtures/editorPayloads.json, fixtures/assistantPayloads.json; written by
 * fixtures/capture_editor_payloads.mjs and capture_assistant_payloads.mjs):
 * what every test that reads them relies on without saying so.
 */

import { describe, expect, it } from "vitest";

import type { Catalog, PreviewBody } from "../lib/editorTypes";
import assistantPayloads from "./fixtures/assistantPayloads.json";
import editorPayloads from "./fixtures/editorPayloads.json";
import kitCatalog from "./fixtures/kitCatalog.json";
import { captured } from "./editorHarness";

type Entry = { status: number; body: unknown };

const files: Record<string, Record<string, unknown>> = {
  "editorPayloads.json": editorPayloads as unknown as Record<string, unknown>,
  "assistantPayloads.json": assistantPayloads as unknown as Record<string, unknown>,
};

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/** Every object inside a value, with the path it is at. */
function objectsIn(value: unknown, path = "", out: [string, Record<string, unknown>][] = []) {
  if (Array.isArray(value)) value.forEach((item, i) => objectsIn(item, `${path}/${i}`, out));
  else if (isObject(value)) {
    out.push([path, value]);
    for (const [key, item] of Object.entries(value)) objectsIn(item, `${path}/${key}`, out);
  }
  return out;
}

/** The preview bodies a file holds, wherever they are (an answer of the
 *  preview routes, the `preview` of an assistant answer). */
function previewsIn(file: Record<string, unknown>): [string, Record<string, unknown>][] {
  return objectsIn(file).filter(([, o]) => "preview_id" in o && "expanded_operations" in o);
}

describe.each(Object.entries(files))("%s", (_name, file) => {
  it("says how it was captured, and every entry is a status with the body the service answered", () => {
    expect(String(file._note)).toContain("capture-fixtures.mjs");
    const entries = Object.entries(file).filter(([key]) => !key.startsWith("_"));
    expect(entries.length).toBeGreaterThan(10);
    for (const [key, entry] of entries) {
      expect(isObject(entry), key).toBe(true);
      expect(typeof (entry as Entry).status, key).toBe("number");
      expect(isObject((entry as Entry).body), key).toBe(true);
    }
  });

  it("every preview body carries the route mismatches and the companion fixes, possibly empty", () => {
    const previews = previewsIn(file);
    expect(previews.length).toBeGreaterThan(0);
    for (const [path, body] of previews) {
      const preview = body as unknown as PreviewBody;
      expect(Array.isArray(preview.route_mismatches), path).toBe(true);
      expect(Array.isArray(preview.companion_fixes), path).toBe(true);
    }
  });

  it("holds no path of the machine it was captured on", () => {
    const text = JSON.stringify(file);
    expect(text).not.toMatch(/\/tmp\/|\/root\/|\/Users\/|[A-Z]:\\\\/);
  });
});

describe("editorPayloads.json", () => {
  it("holds the whole catalog of the service: the operations and kits of the catalog the forms are tested on", () => {
    const catalog: Catalog = captured.catalog().body;
    const other = kitCatalog as unknown as Pick<Catalog, "operations" | "kits" | "groups">;
    expect(catalog.kits.length).toBeGreaterThan(0);
    expect(catalog.operations).toEqual(other.operations);
    expect(catalog.kits).toEqual(other.kits);
    expect(catalog.groups).toEqual(other.groups);
    // It is the catalog of an empty draft: every reference kind is there, and
    // none has an entry but the context references.
    const references = catalog.helpers.references ?? {};
    expect(Object.keys(references).length).toBeGreaterThan(10);
    for (const [kind, entries] of Object.entries(references)) {
      if (kind !== "context_role") expect(entries, kind).toEqual([]);
    }
    expect(references.context_role.length).toBeGreaterThan(0);
  });

  it("lists the two drafts the capture saved, newest first, under the stand-in directory", () => {
    const listing = captured.drafts().body as { drafts: { label: string; saved_at: string }[]; directory: string };
    expect(listing.drafts.map((draft) => draft.label)).toEqual(["first steps", "my draft"]);
    expect(listing.drafts[0].saved_at > listing.drafts[1].saved_at).toBe(true);
    expect(String(captured.saveInvalid().body.path).startsWith(`${listing.directory}/`)).toBe(true);
  });
});

describe("assistantPayloads.json", () => {
  const file = files["assistantPayloads.json"];

  it("holds no key: no field that would carry one, and nothing shaped like one", () => {
    for (const [path, object] of objectsIn(file)) {
      for (const key of Object.keys(object)) {
        expect(/api[_-]?key|authorization|secret|token/i.test(key), `${path}/${key}`).toBe(false);
      }
    }
    const text = JSON.stringify(file);
    expect(text).not.toMatch(/Bearer\s|sk-[A-Za-z0-9]/);
    // The model endpoint was on the loopback interface.
    const connected = (file.status_connected as Entry).body as { base_url: string; key_scrubbed: boolean };
    expect(connected.base_url).toMatch(/^http:\/\/127\.0\.0\.1:\d+\/v1$/);
    expect(connected.key_scrubbed).toBe(true);
  });

  it("the proposal of an answer is the pending preview the session lists and the preview route returns", () => {
    const answer = (file.message_with_preview as Entry).body as {
      proposals: { preview_id: string }[];
      preview: PreviewBody;
    };
    const byId = (file.get_preview as Entry).body as PreviewBody;
    const state = (file.state_connected as Entry).body as { pending_previews: { preview_id: string; origin: string }[] };
    expect(answer.proposals).toHaveLength(1);
    expect(answer.preview.preview_id).toBe(answer.proposals[0].preview_id);
    expect(answer.preview.origin).toBe("assistant");
    expect(byId).toEqual(answer.preview);
    expect(state.pending_previews.map((p) => [p.preview_id, p.origin])).toEqual([
      [answer.preview.preview_id, "assistant"],
    ]);
  });
});
