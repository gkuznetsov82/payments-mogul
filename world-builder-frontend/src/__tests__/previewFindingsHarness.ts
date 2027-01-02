/* Test harness for the two editor findings of a preview (spec 97 §Fitting
 * kits to existing routes, Mismatch report; §Companion fixes): the payloads
 * captured from the running service (fixtures/previewFindingsPayloads.json,
 * written by fixtures/capture_preview_findings.py) and a mocked `fetch` that
 * answers one editor process holding the small world of that capture.
 *
 * `default_*` are previews on the shipped default world (`default_offer_*`
 * and `default_withheld_*` after the setup batches of the capture script);
 * `small_*` are whole flows on a small world built from the kits. A preview body of the fixture
 * is as the service answered it, without `document` and `analysis`.
 */

import payloads from "./fixtures/previewFindingsPayloads.json";
import type {
  AssistantMessageResult,
  AssistantStatus,
  Catalog,
  CompanionFix,
  OperationCall,
  PreviewBody,
  SessionState,
} from "../lib/editorTypes";
import { installFetch, type Captured, type RecordedCall, type Route } from "./editorHarness";

const raw = payloads as unknown as Record<string, Captured & { request?: { text: string } }>;

function cap<T>(name: string): Captured<T> & { request?: { text: string } } {
  const entry = raw[name];
  if (!entry || typeof entry !== "object" || !("status" in entry)) {
    throw new Error(`no captured payload '${name}'`);
  }
  // A deep copy, so a test cannot change the fixture for the next one.
  return JSON.parse(JSON.stringify(entry));
}

/** The captured answers, by what the service was asked. */
export const findings = {
  templates: () => cap<{ ok: boolean; templates: string[] }>("templates"),

  // The shipped default world, unchanged.
  /** A second product on a shipped issuer: invalid, one party fix. */
  secondProduct: () => cap<PreviewBody>("default_second_product"),
  /** The same batch followed by the fix's operations: valid, no fix. */
  secondProductFixed: () => cap<PreviewBody>("default_second_product_fixed"),
  /** A prepaid issuer whose ids no route delivers: valid, two mismatches. */
  issuerAuthorIds: () => cap<PreviewBody>("default_issuer_author_ids"),
  /** Both in one batch: two mismatches and the fix. */
  both: () => cap<PreviewBody>("default_both"),
  /** An edit that gives neither. */
  unrelated: () => cap<PreviewBody>("default_unrelated"),

  // The default world with its Pop unbanked and a second fee per load on the
  // rail, under an id of its own, triggered by `Load` alone (criterion 33).
  /** Banking the Pop again: invalid, the debtor fix and one optional change. */
  offerBank: () => cap<PreviewBody>("default_offer_bank"),
  /** The same batch followed by the fix's operations: valid, the optional change alone. */
  offerBankFixed: () => cap<PreviewBody>("default_offer_bank_fixed"),
  /** The batch, the fix and the optional change: valid, nothing offered. */
  offerBankFixedOffered: () => cap<PreviewBody>("default_offer_bank_fixed_offered"),

  // The default world with a fee side read through a role that both issuers
  // bind to the first issuer's vendor (criterion 38).
  /** A second product on that issuer: invalid, a fix for the other sides and one withheld fix. */
  withheldSecondProduct: () => cap<PreviewBody>("default_withheld_second_product"),
  /** The same batch followed by the fix's operations: still invalid, no fix, the withheld fix alone. */
  withheldSecondProductFixed: () => cap<PreviewBody>("default_withheld_second_product_fixed"),

  // The small world, with one banked Pop.
  /** The draft the page attaches to: two MCP proposals and two of the assistant wait. */
  current: () => cap<SessionState>("small_current"),
  catalog: () => cap<Catalog>("small_catalog"),
  assistantStatus: () => cap<AssistantStatus>("small_assistant_status"),
  /** An MCP host's preview of unbanking the Pop: invalid, the debtor fix. */
  mcpUnbank: () => cap<PreviewBody>("small_mcp_preview_unbank"),
  /** An MCP host's preview of a channel the card does not post for: valid, one mismatch. */
  mcpKiosk: () => cap<PreviewBody>("small_mcp_preview_kiosk"),
  /** The page's own preview of unbanking the Pop. */
  unbank: () => cap<PreviewBody>("small_preview_unbank"),
  /** Unbank followed by the fix's operations: valid, no fix. */
  unbankFixed: () => cap<PreviewBody>("small_preview_unbank_fixed"),
  /** Unbank, the channel and the fix: valid, no fix, the mismatch still there. */
  unbankKioskFixed: () => cap<PreviewBody>("small_preview_unbank_kiosk_fixed"),
  /** The assistant proposes to unbank the Pop. */
  assistantUnbank: () => cap<AssistantMessageResult>("small_assistant_message_unbank"),
  /** The assistant proposes both changes as one batch: the fix and the mismatch. */
  assistantKiosk: () => cap<AssistantMessageResult>("small_assistant_message_kiosk"),
  /** The session after the batch with the fix was confirmed. */
  applied: () => cap<SessionState>("small_apply_unbank_fixed"),
  /** The session after one undo. */
  undone: () => cap<SessionState>("small_undo_unbank_fixed"),
};

/** The one companion fix a captured preview offers. */
export function onlyFix(body: PreviewBody): CompanionFix {
  if (body.companion_fixes.length !== 1) {
    throw new Error(`expected one companion fix, got ${body.companion_fixes.length}`);
  }
  return body.companion_fixes[0];
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/**
 * One editor process that has the small world open, as far as these tests
 * need it. It answers with the captured payloads only:
 *
 *   GET  /session/current           the draft, valid, with the waiting proposals
 *   GET  /session/{id}/preview/{p}  the two MCP proposals, by id
 *   POST /session/{id}/preview      by batch: unbank; unbank + fix; unbank + kiosk + fix
 *   POST /session/{id}/apply        the preview of unbank + fix -> the applied state
 *   POST /session/{id}/undo         -> the undone state
 *   POST .../assistant/message      by the text of the two captured messages
 *
 * A request it has no captured answer for is a 404, and is listed in
 * `unanswered` so that a test can say none was made.
 */
export function smallService(options: { extra?: Route } = {}) {
  let state: SessionState = findings.current().body;
  const sessionId = state.session_id;
  const unanswered: RecordedCall[] = [];
  const previews = [findings.unbank(), findings.unbankFixed(), findings.unbankKioskFixed()];
  const pending = [findings.mcpUnbank(), findings.mcpKiosk()];
  const messages = [findings.assistantUnbank(), findings.assistantKiosk()];
  const ok = <T,>(body: T): Captured<T> => ({ status: 200, body });

  const answer: Route = (call) => {
    const { method, path, body } = call;
    if (method === "GET" && path === "/templates") return findings.templates();
    if (method === "GET" && path === "/session/current") return ok(state);
    const prefix = `/session/${sessionId}`;
    if (!path.startsWith(prefix)) return undefined;
    const rest = path.slice(prefix.length).split("?")[0];
    if (method === "GET" && rest === "") return ok(state);
    if (method === "GET" && rest === "/operations") return findings.catalog();
    if (method === "GET" && rest === "/assistant") return findings.assistantStatus();
    if (method === "GET" && rest.startsWith("/preview/")) {
      const id = decodeURIComponent(rest.slice("/preview/".length));
      return pending.find((p) => p.body.preview_id === id);
    }
    if (method === "POST" && rest === "/preview") {
      return previews.find((p) => same(p.body.operations, body?.operations));
    }
    if (method === "POST" && rest === "/apply") {
      if (body?.preview_id !== findings.unbankFixed().body.preview_id) return undefined;
      state = findings.applied().body;
      return ok(state);
    }
    if (method === "POST" && rest === "/undo") {
      if (state.undo_depth === 0) return undefined;
      state = findings.undone().body;
      return ok(state);
    }
    if (method === "POST" && rest === "/assistant/message") {
      return messages.find((m) => m.request?.text === body?.text);
    }
    return undefined;
  };

  const { calls } = installFetch((call) => {
    const extra = options.extra?.(call);
    if (extra) return extra;
    const found = answer(call);
    if (!found) unanswered.push(call);
    return found;
  });

  return {
    calls,
    unanswered,
    sessionId,
    /** The session state the fake currently holds. */
    get state() {
      return state;
    },
    callsTo: (method: string, pathEnd: string) =>
      calls.filter((c) => c.method === method && c.path.split("?")[0].endsWith(pathEnd)),
    /** The batches sent to `POST /preview`, in order. */
    previewed: (): OperationCall[][] =>
      calls
        .filter((c) => c.method === "POST" && c.path.endsWith("/preview"))
        .map((c) => c.body.operations as OperationCall[]),
  };
}
