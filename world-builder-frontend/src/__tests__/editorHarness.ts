/* Test harness for the editor (spec 97): a mocked `fetch` that answers the
 * session API with payloads captured from the running service
 * (fixtures/editorPayloads.json, written by
 * fixtures/capture_editor_payloads.mjs), and a small stateful stand-in for
 * one session so the App flows can be driven end to end. The catalog it
 * serves is the whole catalog of the service, for an empty draft.
 */

import { vi } from "vitest";

import payloads from "./fixtures/editorPayloads.json";
import type {
  Catalog,
  CatalogEntry,
  PreviewBody,
  RefusalBody,
  SessionState,
} from "../lib/editorTypes";

export interface Captured<T = unknown> {
  status: number;
  body: T;
}

const raw = payloads as unknown as Record<string, Captured>;

function cap<T>(name: string): Captured<T> {
  const entry = raw[name];
  if (!entry || typeof entry !== "object" || !("status" in entry)) {
    throw new Error(`no captured payload '${name}'`);
  }
  // A deep copy, so a test cannot change the fixture for the next one.
  return JSON.parse(JSON.stringify(entry)) as Captured<T>;
}

/** The captured answers, by what the service was asked. */
export const captured = {
  templates: () => cap<{ ok: boolean; templates: string[] }>("templates"),
  catalog: () => cap<Catalog>("catalog"),
  openBlank: () => cap<SessionState>("open_blank"),
  openValid: () => cap<SessionState>("open_valid"),
  openDraft: () => cap<SessionState>("open_draft"),
  previewVendor: () => cap<PreviewBody>("preview_vendor"),
  previewRefusedMissingField: () => cap<RefusalBody>("preview_refused_missing_field"),
  previewDeleteVendorRefused: () => cap<RefusalBody>("preview_delete_vendor_refuse"),
  previewDeleteVendorCascade: () => cap<PreviewBody>("preview_delete_vendor_cascade"),
  previewSetOwnFunds: () => cap<PreviewBody>("preview_set_own_funds"),
  previewUpdateProductLink: () => cap<PreviewBody>("preview_update_product_link"),
  applyVendor: () => cap<SessionState>("apply_vendor"),
  applyStale: () => cap<RefusalBody>("apply_stale"),
  undoVendor: () => cap<SessionState>("undo_vendor"),
  undoNothing: () => cap<RefusalBody>("undo_nothing"),
  redoVendor: () => cap<SessionState>("redo_vendor"),
  saveInvalid: () => cap<Record<string, unknown>>("save_invalid"),
  stateAfterSave: () => cap<SessionState>("state_after_save"),
  drafts: () => cap<{ drafts: unknown[]; directory: string }>("drafts"),
  exportRefused: () => cap<RefusalBody>("export_refused"),
  exportOk: () => cap<{ normalized_yaml: string }>("export_ok"),
  closeDirty: () => cap<RefusalBody>("close_dirty"),
  closeClean: () => cap<Record<string, unknown>>("close_clean"),
};

export function catalogEntry(name: string): CatalogEntry {
  const entry = captured.catalog().body.operations.find((e) => e.name === name);
  if (!entry) throw new Error(`the captured catalog has no '${name}'`);
  return entry;
}

export interface RecordedCall {
  method: string;
  path: string;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  body: any;
}

export type Route = (call: RecordedCall) => Captured | undefined;

/** A `Response`-like object, as the client reads one. */
export function respond(status: number, body: unknown): Response {
  const text = typeof body === "string" ? body : JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    text: () => Promise.resolve(text),
    json: () => Promise.resolve(typeof body === "string" ? JSON.parse(body) : body),
  } as Response;
}

/** Install a `fetch` that answers from `route`; an unrouted path is a 404,
 *  as FastAPI answers one. Returns the recorded calls. */
export function installFetch(route: Route): { calls: RecordedCall[] } {
  const calls: RecordedCall[] = [];
  globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const call: RecordedCall = {
      method: (init?.method ?? "GET").toUpperCase(),
      path: String(input),
      body: typeof init?.body === "string" && init.body ? JSON.parse(init.body) : undefined,
    };
    calls.push(call);
    const answer = route(call);
    if (!answer) return Promise.resolve(respond(404, { detail: "Not Found" }));
    return Promise.resolve(respond(answer.status, answer.body));
  }) as typeof fetch;
  return { calls };
}

const ok = <T,>(body: T): Captured<T> => ({ status: 200, body });

export interface FakeServiceOptions {
  /** Answer of `POST /session/{id}/preview`, by the submitted batch. */
  preview?: (operations: { op: string; args: Record<string, unknown> }[]) => Captured | undefined;
  /** Answer of `GET /session/current` (default: no session open). */
  current?: SessionState | null;
  /** Extra routes tried first. */
  extra?: Route;
}

/**
 * One editor process, as far as these tests need it. It answers with the
 * captured payloads and moves between the captured session states:
 *
 *   open blank_v3  -> rev 0, invalid, clean
 *   apply          -> rev 1, vendor + product + profile, dirty, undo 1
 *   undo           -> rev 2, blank again, clean, redo 1
 *   redo           -> rev 3, dirty
 *   save           -> clean, draft id set
 *   open yaml      -> the valid prototype_v0 world
 *   open draft     -> the saved invalid draft
 */
export function fakeService(options: FakeServiceOptions = {}) {
  let state: SessionState | null = null;
  const closed: { sessionId: string; onDirty: string | undefined }[] = [];

  const route: Route = (call) => {
    const extra = options.extra?.(call);
    if (extra) return extra;
    const { method, path, body } = call;
    if (method === "GET" && path === "/templates") return captured.templates();
    if (method === "GET" && path === "/drafts") return captured.drafts();
    if (method === "GET" && path === "/session/current") {
      return ok(options.current ?? { ok: true, session_id: null });
    }
    if (method === "POST" && path === "/session/open") {
      if (body?.draft_id) state = captured.openDraft().body;
      else if (body?.template === "blank_v3") state = captured.openBlank().body;
      else if (body?.template) return { status: 400, body: { ok: false, reason: "unknown_template", message: "not a template" } };
      else state = captured.openValid().body;
      return ok(state);
    }
    const m = /^\/session\/([^/?]+)(\/[^?]*)?(\?.*)?$/.exec(path);
    if (!m) return undefined;
    if (!state) {
      return {
        status: 404,
        body: { ok: false, reason: "session_not_found", message: `no open session '${m[1]}'` },
      };
    }
    switch (`${method} ${m[2] ?? ""}`) {
      case "GET ":
        return ok(state);
      case "GET /operations":
        return captured.catalog();
      case "POST /preview": {
        const answer = options.preview?.(body.operations);
        if (answer) return answer;
        return captured.previewVendor();
      }
      case "POST /apply":
        state = captured.applyVendor().body;
        return ok(state);
      case "POST /undo":
        if (state.undo_depth === 0) return captured.undoNothing();
        state = captured.undoVendor().body;
        return ok(state);
      case "POST /redo":
        state = captured.redoVendor().body;
        return ok(state);
      case "POST /save":
        state = captured.stateAfterSave().body;
        return captured.saveInvalid();
      case "POST /export":
        return state.validation.valid ? captured.exportOk() : captured.exportRefused();
      case "POST /close": {
        if (state.dirty && !body?.on_dirty) return captured.closeDirty();
        closed.push({ sessionId: m[1], onDirty: body?.on_dirty });
        const saved = state.dirty && body?.on_dirty === "save" ? captured.saveInvalid().body : null;
        state = null;
        return ok({ ok: true, session_id: m[1], closed: true, saved });
      }
      default:
        return undefined;
    }
  };

  const { calls } = installFetch(route);
  return {
    calls,
    closed,
    /** The session state the fake currently holds. */
    get state() {
      return state;
    },
    callsTo: (method: string, pathEnd: string) =>
      calls.filter((c) => c.method === method && c.path.split("?")[0].endsWith(pathEnd)),
  };
}
