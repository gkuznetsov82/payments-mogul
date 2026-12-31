/* Harness of the guided-delete, graph-action and diagnostic tests: a mocked
 * `fetch` that answers the session API with payloads captured from the
 * running service (fixtures/deleteFlowPayloads.json).
 *
 * The world is configs/prototype_v0.yaml with two more products on the
 * issuer (`prod_gift_alpha`, which `pop_main` links to, and
 * `prod_travel_alpha`, which nothing links to), a calendar `cal_main`, a
 * region `region_home` on that calendar, and the issuer in that region. The
 * merchants vendor owns one product, `prod_card_acceptance`, which the
 * channel link of `pop_main` names: a vendor's last product.
 */

import payloads from "./fixtures/deleteFlowPayloads.json";
import type { Catalog, PreviewBody, RefusalBody, SessionState } from "../lib/editorTypes";
import { captured, installFetch, type Captured, type RecordedCall, type Route } from "./editorHarness";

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
export const deleteCaptured = {
  catalog: () => cap<Catalog>("catalog"),
  open: () => cap<SessionState>("open"),
  /** `delete_product` of the linked product, default `on_reference`: refused. */
  productRefused: () => cap<RefusalBody>("product_refused"),
  /** Rebind of the link to a product that is not in the document. */
  productRebindMissing: () => cap<RefusalBody>("product_rebind_missing"),
  /** Rebind of the link to a product the Pop already links to. */
  productRebindDuplicate: () => cap<RefusalBody>("product_rebind_duplicate"),
  productRebindOk: () => cap<PreviewBody>("product_rebind_ok"),
  productRemoveDependents: () => cap<PreviewBody>("product_remove_dependents"),
  productApplied: () => cap<SessionState>("product_applied"),
  productUndone: () => cap<SessionState>("product_undone"),
  openCalendar: () => cap<SessionState>("open_calendar"),
  /** `delete_calendar` while a region uses it: refused. */
  calendarRefused: () => cap<RefusalBody>("calendar_refused"),
  /** `remove_dependents` cannot settle a region's calendar: refused again. */
  calendarRemoveDependentsBlocked: () => cap<RefusalBody>("calendar_remove_dependents_blocked"),
  calendarCascade: () => cap<PreviewBody>("calendar_cascade"),
  calendarApplied: () => cap<SessionState>("calendar_applied"),
  calendarUndone: () => cap<SessionState>("calendar_undone"),
  openChannel: () => cap<SessionState>("open_channel"),
  /** `delete_product` of the merchants vendor's last product: refused, and
   *  only the cascade can be used. */
  channelRefused: () => cap<RefusalBody>("channel_refused"),
  /** The cascade: the product, its vendor and the channel link. */
  channelCascade: () => cap<PreviewBody>("channel_cascade"),
  channelApplied: () => cap<SessionState>("channel_applied"),
  channelUndone: () => cap<SessionState>("channel_undone"),
  /** One batch of two deletes, `BATCH_OF_TWO`, both with the default
   *  `on_reference`: the first asks, and its paths hold for the batch. */
  batchRefused: () => cap<RefusalBody>("batch_refused"),
  /** The same batch with `remove_dependents` on the first delete: the second
   *  delete asks its own question. */
  batchCalendarQuestion: () => cap<RefusalBody>("batch_calendar_question"),
  /** Both answered: `remove_dependents` and `cascade`. */
  batchSettled: () => cap<PreviewBody>("batch_settled"),
  /** `LAST_PRODUCT_THEN_ANOTHER`: the delete of the merchants vendor's last
   *  product, then a `create_product` on that vendor. The vendor stands in
   *  this batch, and a cascade would remove it before the later operation. */
  openChannelBatch: () => cap<SessionState>("open_channel_batch"),
  channelBatchRefused: () => cap<RefusalBody>("channel_batch_refused"),
  /** The whole batch with `remove_dependents` on the delete. */
  channelBatchRemoveDependents: () => cap<PreviewBody>("channel_batch_remove_dependents"),
  /** The cascade the refusal called unusable, asked for all the same. */
  channelBatchCascadeRefused: () => cap<RefusalBody>("channel_batch_cascade_refused"),
  /** That batch confirmed: both operations applied as one batch. */
  channelBatchApplied: () => cap<SessionState>("channel_batch_applied"),
  /** One undo: both taken back. */
  channelBatchUndone: () => cap<SessionState>("channel_batch_undone"),
  /** `delete_vendor` of the issuer: the Pop links to two of its products. */
  vendorRefused: () => cap<RefusalBody>("vendor_refused"),
  /** The same world with a Pop link to a product that does not exist. */
  openBroken: () => cap<SessionState>("open_broken"),
};

export const GIFT_LINK_PATH = "world.pops[pop_main].product_links[vendor_alpha/prod_gift_alpha]";
export const PREPAID_LINK_PATH = "world.pops[pop_main].product_links[vendor_alpha/prod_prepaid_alpha]";
export const CHANNEL_LINK_PATH =
  "world.pops[pop_main].channel_links[vendor_merchants_row/prod_card_acceptance]";

/** The two deletes of the `batch*` captures. */
export const BATCH_OF_TWO = [
  { op: "delete_product", args: { product_id: "prod_gift_alpha", vendor_id: "vendor_alpha" } },
  { op: "delete_calendar", args: { calendar_id: "cal_main" } },
];

/** The two operations of the `channelBatch*` captures. */
export const LAST_PRODUCT_THEN_ANOTHER = [
  { op: "delete_product", args: { product_id: "prod_card_acceptance", vendor_id: "vendor_merchants_row" } },
  {
    op: "create_product",
    args: {
      vendor_id: "vendor_merchants_row",
      product_id: "prod_second_row",
      product_label: "Second product",
      product_class: "GenericProduct",
    },
  },
];

type Call = { op: string; args: Record<string, unknown> };

/** Which captured session the fake opens and moves through. `channelBatch`
 *  is the session of `LAST_PRODUCT_THEN_ANOTHER`: it answers previews of that
 *  batch of two operations and no other. */
export type DeleteFamily = "product" | "calendar" | "channel" | "channelBatch" | "broken";

const ok = <T,>(body: T): Captured<T> => ({ status: 200, body });

function answerProductPreview(call: Call): Captured | undefined {
  if (call.op !== "delete_product") return undefined;
  const mode = call.args.on_reference;
  if (mode === undefined || mode === "refuse") return deleteCaptured.productRefused();
  if (mode === "remove_dependents") return deleteCaptured.productRemoveDependents();
  if (mode === "rebind") {
    const map = (call.args.rebind_map ?? {}) as Record<string, { product_id?: string } | undefined>;
    const target = map[GIFT_LINK_PATH] ?? map["*"];
    if (target?.product_id === "prod_travel_alpha") return deleteCaptured.productRebindOk();
    if (target?.product_id === "prod_prepaid_alpha") return deleteCaptured.productRebindDuplicate();
    if (target?.product_id === "prod_missing") return deleteCaptured.productRebindMissing();
    return undefined;
  }
  return undefined;
}

function answerCalendarPreview(call: Call): Captured | undefined {
  if (call.op !== "delete_calendar") return undefined;
  const mode = call.args.on_reference;
  if (mode === undefined || mode === "refuse") return deleteCaptured.calendarRefused();
  if (mode === "remove_dependents") return deleteCaptured.calendarRemoveDependentsBlocked();
  if (mode === "cascade") return deleteCaptured.calendarCascade();
  return undefined;
}

function answerChannelPreview(call: Call): Captured | undefined {
  if (call.op !== "delete_product" || call.args.product_id !== "prod_card_acceptance") return undefined;
  const mode = call.args.on_reference;
  if (mode === undefined || mode === "refuse") return deleteCaptured.channelRefused();
  if (mode === "cascade") return deleteCaptured.channelCascade();
  return undefined;
}

/** The batch of `LAST_PRODUCT_THEN_ANOTHER`, with the path asked for on the
 *  delete. */
function answerChannelBatchPreview(operations: Call[]): Captured | undefined {
  if (operations.length !== LAST_PRODUCT_THEN_ANOTHER.length) return undefined;
  const same = operations.every(
    (call, i) =>
      call.op === LAST_PRODUCT_THEN_ANOTHER[i].op &&
      call.args.product_id === LAST_PRODUCT_THEN_ANOTHER[i].args.product_id,
  );
  if (!same) return undefined;
  const mode = operations[0].args.on_reference;
  if (mode === undefined || mode === "refuse") return deleteCaptured.channelBatchRefused();
  if (mode === "remove_dependents") return deleteCaptured.channelBatchRemoveDependents();
  if (mode === "cascade") return deleteCaptured.channelBatchCascadeRefused();
  return undefined;
}

type SingleFamily = Exclude<DeleteFamily, "broken" | "channelBatch">;

const PREVIEW_ANSWER: Record<SingleFamily, (call: Call) => Captured | undefined> = {
  product: answerProductPreview,
  calendar: answerCalendarPreview,
  channel: answerChannelPreview,
};

/**
 * One editor process, as far as these tests need it:
 *
 *   open            -> rev 0, valid, clean (the family's world)
 *   preview         -> the captured answer for that delete and that path
 *   apply           -> rev 1, the delete applied, dirty, undo 1
 *   undo            -> rev 2, the world again, redo 1
 *
 * In the `channelBatch` family the preview is the batch of two operations,
 * apply puts both in the document and one undo takes both back.
 *
 * A preview the captures do not hold answers 404, so a test cannot pass on a
 * request the service was never asked.
 */
export function deleteService(family: DeleteFamily = "product", extra?: Route) {
  let state: SessionState | null = null;
  let lastPreviewId: string | null = null;

  const opened = () =>
    family === "broken"
      ? deleteCaptured.openBroken().body
      : family === "calendar"
        ? deleteCaptured.openCalendar().body
        : family === "channel"
          ? deleteCaptured.openChannel().body
          : family === "channelBatch"
            ? deleteCaptured.openChannelBatch().body
            : deleteCaptured.open().body;

  const route: Route = (call: RecordedCall) => {
    const first = extra?.(call);
    if (first) return first;
    const { method, path, body } = call;
    if (method === "GET" && path === "/templates") return captured.templates();
    if (method === "GET" && path === "/session/current") return ok({ ok: true, session_id: null });
    if (method === "POST" && path === "/session/open") {
      state = opened();
      return ok(state);
    }
    const m = /^\/session\/([^/?]+)(\/[^?]*)?(\?.*)?$/.exec(path);
    if (!m || !state) return undefined;
    switch (`${method} ${m[2] ?? ""}`) {
      case "GET ":
        return ok(state);
      case "GET /operations":
        return deleteCaptured.catalog();
      case "POST /preview": {
        const operations = body.operations as Call[];
        const answer =
          family === "channelBatch"
            ? answerChannelBatchPreview(operations)
            : operations.length === 1
              ? PREVIEW_ANSWER[family === "broken" ? "product" : family](operations[0])
              : undefined;
        if (answer && answer.status === 200) {
          lastPreviewId = (answer.body as PreviewBody).preview_id;
        }
        return answer;
      }
      case "POST /apply": {
        if (!lastPreviewId || body?.preview_id !== lastPreviewId) return captured.applyStale();
        if (family === "calendar") state = deleteCaptured.calendarApplied().body;
        else if (family === "channel") state = deleteCaptured.channelApplied().body;
        else if (family === "channelBatch") {
          if (lastPreviewId !== deleteCaptured.channelBatchRemoveDependents().body.preview_id) return undefined;
          state = deleteCaptured.channelBatchApplied().body;
        }
        else if (lastPreviewId === deleteCaptured.productRemoveDependents().body.preview_id) {
          state = deleteCaptured.productApplied().body;
        } else return undefined;
        return ok(state);
      }
      case "POST /undo":
        state =
          family === "calendar"
            ? deleteCaptured.calendarUndone().body
            : family === "channel"
              ? deleteCaptured.channelUndone().body
              : family === "channelBatch"
                ? deleteCaptured.channelBatchUndone().body
                : deleteCaptured.productUndone().body;
        return ok(state);
      default:
        return undefined;
    }
  };

  const { calls } = installFetch(route);
  return {
    calls,
    get state() {
      return state;
    },
    callsTo: (method: string, pathEnd: string) =>
      calls.filter((c) => c.method === method && c.path.split("?")[0].endsWith(pathEnd)),
  };
}
