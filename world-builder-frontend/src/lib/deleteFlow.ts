// The guided delete (spec 97 §Delete, ADR-0012 decisions 22, 27 and 29), as
// the page follows it.
//
// A delete with the default `on_reference` is refused while references
// remain, and the refusal lists them. The author then chooses a path: rebind
// every reference to another target, remove the dependents, or cascade. The
// refusal says which paths can be used (`details.choices`), why each other
// path cannot (`details.unavailable`), and what a cascade deletes beyond the
// target (`details.also_deletes`: the vendor of a last product). A delete of a
// vendor's last product that nothing references is refused the same way, with
// its own reason, and offers the cascade. The chosen path is PREVIEWED (the
// same delete with `on_reference`, and `rebind_map` for a rebind); the
// ordinary preview dialog lists what it removes and rebinds, and only Confirm
// applies it. The service may refuse the chosen path too (a rebind target
// that does not exist); the author then chooses again.
//
// In a batch of several operations the paths of a refusal hold for that
// batch: the service tries each one with the other operations, so a path a
// later operation rules out arrives in `details.unavailable` with where the
// batch is refused. When the chosen path stands and another delete of the
// batch then asks its own question, the flow that follows is that
// operation's: its references, its paths.
//
// A rebind target is the closed group the catalog declares for the delete
// (`rebind_map`): id field -> id. `rebind_map` maps the path of a reference,
// or `*` for every reference it does not name, to such a group.
//
// Nothing here validates. The reference list, the paths, their reasons and
// every refusal are the service's. `rebindCandidates` only offers ids the
// draft already holds as suggestions; the service decides whether a target is
// valid.

import type { PreviewState } from "../hooks/useEditorSession";
import type {
  AlsoDeleted,
  Catalog,
  OnReference,
  OperationCall,
  RebindMap,
  RebindTarget,
  Refusal,
} from "./editorTypes";
import { formatValue, knownValuesByKey } from "./editorFormat";

/** The refusal reason of a delete that still has references. */
export const REFERENCES_REMAIN = "references_remain";

/** The refusal reason of a delete of a vendor's last product on a path other
 *  than cascade. It offers paths like `references_remain` does. */
export const LAST_PRODUCT = "would_leave_vendor_without_product";

/** The paths that settle references, in the order the dialog shows them. */
export const DELETE_PATHS: OnReference[] = ["rebind", "remove_dependents", "cascade"];

/** One field that still names the entity (`Reference.to_dict` of the service). */
export interface DeleteReference {
  path: string;
  kind: string | null;
  description: string | null;
  owner: { kind: string | null; id: string | null } | null;
  /** Kind of the entity the field names: `vendor`, `product`, `pop`, ... */
  targetKind: string | null;
  /** The key of the entity the field names now. */
  target: Record<string, unknown> | null;
  current: unknown;
}

/** A path the author chose that the service refused. */
export interface DeleteAttempt {
  onReference: OnReference;
  rebindMap: Record<string, unknown> | null;
  status: number;
  reason: string | null;
  message: string;
  /** The reference path the refusal names, when it names one. */
  path: string | null;
}

/** One guided delete, from the first refusal until a path previews or the
 *  author cancels. */
export interface DeleteFlow {
  /** The batch as first submitted. */
  operations: OperationCall[];
  /** Index of the refused delete in that batch. */
  index: number;
  /** The first refusal of the flow. */
  refusal: Refusal;
  /** Every reference a refusal of this flow has named, by path, first seen first. */
  references: DeleteReference[];
  /** The `on_reference` values the catalog entry of the operation offers
   *  (`delete_pop` offers no rebind). */
  offered: OnReference[];
  /** Paths the service said cannot be used, each with its reason
   *  (`details.unavailable` of every refusal of the flow). */
  unavailable: Record<string, string>;
  /** The last chosen path, when the service refused it. */
  attempt: DeleteAttempt | null;
  /** The refused preview the dialog belongs to. The flow is over once the
   *  page shows another preview. */
  shown: PreviewState;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function text(value: unknown): string | null {
  return typeof value === "string" && value !== "" ? value : null;
}

/** The references a refusal lists (`details.references`), read leniently. */
export function referencesOf(refusal: Refusal | null | undefined): DeleteReference[] {
  const listed = refusal?.details?.references;
  if (!Array.isArray(listed)) return [];
  const out: DeleteReference[] = [];
  for (const entry of listed) {
    if (!isRecord(entry)) continue;
    const path = text(entry.path);
    if (path === null) continue;
    const owner = isRecord(entry.owner)
      ? { kind: text(entry.owner.kind), id: text(entry.owner.id) }
      : null;
    out.push({
      path,
      kind: text(entry.kind),
      description: text(entry.description),
      owner,
      targetKind: text(entry.target_kind),
      target: isRecord(entry.target) ? entry.target : null,
      current: entry.current,
    });
  }
  return out;
}

function mergeReferences(known: DeleteReference[], more: DeleteReference[]): DeleteReference[] {
  const paths = new Set(known.map((r) => r.path));
  const out = [...known];
  for (const ref of more) {
    if (paths.has(ref.path)) continue;
    paths.add(ref.path);
    out.push(ref);
  }
  return out;
}

/** The `on_reference` values a refusal still offers (`details.choices`), or
 *  null when it names none. `cancel` is the dialog's own button. */
export function choicesOf(refusal: Refusal | null | undefined): string[] | null {
  const listed = refusal?.details?.choices;
  if (!Array.isArray(listed)) return null;
  return listed.filter((c): c is string => typeof c === "string");
}

/** The paths a refusal says cannot be used, each with the reason
 *  (`details.unavailable`). */
export function unavailableOf(refusal: Refusal | null | undefined): Record<string, string> {
  const listed = refusal?.details?.unavailable;
  const out: Record<string, string> = {};
  if (!isRecord(listed)) return out;
  for (const [path, why] of Object.entries(listed)) {
    const reason = text(why);
    if (reason !== null) out[path] = reason;
  }
  return out;
}

/** What a cascade deletes beyond the target (`details.also_deletes`). */
export function alsoDeletesOf(refusal: Refusal | null | undefined): AlsoDeleted[] {
  const listed = refusal?.details?.also_deletes;
  if (!Array.isArray(listed)) return [];
  return listed.filter(
    (entry): entry is AlsoDeleted => isRecord(entry) && text(entry.kind) !== null,
  );
}

/** One entity of `also_deletes` in words: its kind and its id, `vendor/product`
 *  for a product and `profile/id` for an entity of a profile. */
export function describeDeleted(entity: AlsoDeleted): string {
  const ids = Object.entries(entity)
    .filter(([key]) => key !== "kind")
    .map(([, value]) => formatValue(value));
  return `${entity.kind.replace(/_/g, " ")} '${ids.join("/")}'`;
}

/** The `on_reference` values the catalog entry of an operation offers, or
 *  null when the operation takes none. */
export function offeredPaths(catalog: Catalog | null, op: string): OnReference[] | null {
  if (!catalog) return null;
  const entry = [...catalog.operations, ...catalog.kits].find((e) => e.name === op);
  const schema = entry?.arguments.properties.on_reference;
  if (!schema) return null;
  const listed = Array.isArray(schema.enum) ? schema.enum : ["refuse", ...DELETE_PATHS];
  return listed.filter((value): value is OnReference =>
    value === "refuse" || (DELETE_PATHS as unknown[]).includes(value),
  );
}

/** Whether a refusal is one of a delete that offers paths: references remain,
 *  or it is a vendor's last product and the refusal names the paths. */
function offersPaths(refusal: Refusal): boolean {
  if (refusal.reason === REFERENCES_REMAIN) return true;
  return refusal.reason === LAST_PRODUCT && choicesOf(refusal) !== null;
}

/** The paths a refusal names, usable or not, in the order the dialog shows
 *  them: what the operation offers when the catalog is not at hand. */
function namedPaths(refusal: Refusal): OnReference[] {
  const usable = choicesOf(refusal) ?? [];
  const reasons = unavailableOf(refusal);
  return DELETE_PATHS.filter((path) => usable.includes(path) || path in reasons);
}

/** Index of the refused delete of a refused preview, or null when the
 *  refusal is not one of a delete that offers paths. */
export function refusedDeleteIndex(
  preview: PreviewState | null,
  catalog: Catalog | null,
): number | null {
  if (!preview || preview.kind !== "refused" || !preview.refusal) return null;
  const refusal = preview.refusal;
  if (!offersPaths(refusal) || refusal.from_kit) return null;
  const index = refusal.index ?? 0;
  const call = preview.operations[index];
  if (!call || offeredPaths(catalog, call.op) === null) return null;
  return index;
}

/** Start a guided delete on the answer of a preview, when that answer is the
 *  refusal of a delete that offers paths. */
export function startDeleteFlow(
  result: PreviewState | null,
  catalog: Catalog | null,
): DeleteFlow | null {
  const index = refusedDeleteIndex(result, catalog);
  if (index === null || !result || result.kind !== "refused" || !result.refusal) return null;
  return flowOf(result, result.refusal, index, catalog);
}

/** The flow of the refused delete at `index` of a refused preview. */
function flowOf(
  result: PreviewState,
  refusal: Refusal,
  index: number,
  catalog: Catalog | null,
): DeleteFlow {
  return {
    operations: result.operations,
    index,
    refusal,
    references: referencesOf(refusal),
    offered: offeredPaths(catalog, result.operations[index].op) ?? namedPaths(refusal),
    unavailable: unavailableOf(refusal),
    attempt: null,
    shown: result,
  };
}

/** Index of the other delete of the batch that asks its own question in this
 *  refusal, or null: the refusal is about the delete of the flow, or it
 *  offers no paths. */
function otherQuestionIndex(flow: DeleteFlow, result: PreviewState, refusal: Refusal | null): number | null {
  if (!refusal || refusal.from_kit || !offersPaths(refusal) || choicesOf(refusal) === null) return null;
  const index = refusal.index;
  if (index === null || index === undefined || index === flow.index) return null;
  return result.operations[index] ? index : null;
}

/** The flow after the author chose a path and the service answered its
 *  preview. A proposed batch ends the flow (the preview dialog takes over); a
 *  refusal keeps it, with the refusal as the last attempt; no answer (the
 *  request failed) leaves it as it was. When the refusal is the question of
 *  another delete of the batch, the chosen path stood: the flow that follows
 *  is that delete's, on the batch as it was sent. */
export function continueDeleteFlow(
  flow: DeleteFlow,
  choice: { onReference: OnReference; rebindMap?: Record<string, unknown> | null },
  result: PreviewState | null,
  catalog: Catalog | null = null,
): DeleteFlow | null {
  if (!result) return flow;
  if (result.kind !== "refused") return null;
  const refusal = result.refusal;
  const other = otherQuestionIndex(flow, result, refusal);
  if (refusal && other !== null) return flowOf(result, refusal, other, catalog);
  return {
    ...flow,
    references: mergeReferences(flow.references, referencesOf(refusal)),
    unavailable: { ...flow.unavailable, ...unavailableOf(refusal) },
    attempt: {
      onReference: choice.onReference,
      rebindMap: choice.rebindMap ?? null,
      status: result.status,
      reason: refusal?.reason ?? result.reason,
      message: refusal?.message ?? result.message,
      path: text(refusal?.details?.path),
    },
    shown: result,
  };
}

/** A chosen path whose preview has been asked for. */
export interface PendingChoice {
  /** The batch sent, as `batchWithChoice` built it. */
  operations: OperationCall[];
  onReference: OnReference;
  rebindMap?: Record<string, unknown> | null;
}

/**
 * The guided delete the page is in, given the preview it shows.
 *
 * `flow` is the flow the author last acted on and `pending` the path whose
 * preview was asked for. A refused preview that is the answer to that path
 * continues the flow; any other refused delete with references starts one;
 * every other preview is none.
 */
export function resolveDeleteFlow(
  flow: DeleteFlow | null,
  pending: PendingChoice | null,
  preview: PreviewState | null,
  catalog: Catalog | null,
): DeleteFlow | null {
  if (!preview || preview.kind !== "refused") return null;
  if (flow) {
    if (flow.shown === preview) return flow;
    if (pending && pending.operations === preview.operations) {
      return continueDeleteFlow(flow, pending, preview, catalog);
    }
  }
  return startDeleteFlow(preview, catalog);
}

/** The batch of a flow with the chosen path on the refused delete. Only that
 *  operation changes; `rebind_map` goes with `rebind` and with nothing else. */
export function batchWithChoice(
  flow: Pick<DeleteFlow, "operations" | "index">,
  onReference: OnReference,
  rebindMap?: Record<string, unknown> | null,
): OperationCall[] {
  return flow.operations.map((call, i) => {
    if (i !== flow.index) return call;
    const args: Record<string, unknown> = { ...(call.args ?? {}) };
    delete args.on_reference;
    delete args.rebind_map;
    args.on_reference = onReference;
    if (onReference === "rebind" && rebindMap) args.rebind_map = rebindMap;
    return { ...call, args };
  });
}

// ------------------------------------------------------------------ rebind
// Suggestions for a rebind target, read from the open draft. A target is the
// group the catalog declares for the delete: the id field of the kind the
// reference names (the last field of `reference.target`) with the new id, and
// for a product its `vendor_id` too. The service checks every target; a
// suggestion it does not accept comes back as `rebind_target_invalid`.

/** A target the author may pick for one reference. */
export interface RebindCandidate {
  /** What the picker shows. */
  label: string;
  /** What goes into `rebind_map`. */
  target: RebindTarget;
  /** A heading the picker groups the candidate under, when it has one. */
  group: string | null;
}

/** Stable text of a target, to compare two of them. */
export function targetKey(target: unknown): string {
  if (!isRecord(target)) return JSON.stringify(target ?? null);
  const sorted: Record<string, unknown> = {};
  for (const key of Object.keys(target).sort()) sorted[key] = target[key];
  return JSON.stringify(sorted);
}

function rows(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value) ? value.filter(isRecord) : [];
}

/** The products the draft declares, with the vendor that owns each. */
function declaredProducts(doc: unknown): { vendorId: string; product: Record<string, unknown> }[] {
  const world = isRecord(doc) && isRecord(doc.world) ? doc.world : null;
  const out: { vendorId: string; product: Record<string, unknown> }[] = [];
  for (const vendor of rows(world?.vendor_agents)) {
    const vendorId = text(vendor.vendor_id);
    if (vendorId === null) continue;
    for (const product of rows(vendor.products)) {
      if (text(product.product_id) !== null) out.push({ vendorId, product });
    }
  }
  return out;
}

/** The profile of the draft with this id, when the target sits in one. */
function profileOf(doc: unknown, profileId: unknown): Record<string, unknown> | null {
  const pipeline = isRecord(doc) && isRecord(doc.pipeline) ? doc.pipeline : null;
  return (
    rows(pipeline?.pipeline_profiles).find((p) => p.pipeline_profile_id === profileId) ?? null
  );
}

/**
 * Other targets of the same kind the draft holds, for one reference.
 *
 * `deleted` is the entity the delete removes (`details.target` of the
 * refusal); it and what goes with it (a deleted vendor's products) are left
 * out. For a product reference the products of the class the reference names
 * now come first: a channel link names a channel, a custodian reference a
 * custodian, and the class of the product being replaced says which.
 */
export function rebindCandidates(
  doc: unknown,
  reference: DeleteReference,
  deleted?: Record<string, unknown> | null,
): RebindCandidate[] {
  const target = reference.target;
  if (!target) return [];
  const fields = Object.keys(target);
  const idField = fields[fields.length - 1];
  if (!idField) return [];
  const currentKey = targetKey(target);
  const deletedVendor = deleted && deleted.kind === "vendor" ? text(deleted.vendor_id) : null;

  if (reference.targetKind === "product") {
    const products = declaredProducts(doc);
    const current = products.find(
      (p) => p.vendorId === target.vendor_id && p.product.product_id === target.product_id,
    );
    const currentClass = text(current?.product.product_class);
    const out: RebindCandidate[] = [];
    for (const { vendorId, product } of products) {
      const productId = text(product.product_id);
      if (productId === null) continue;
      const candidate: RebindTarget = { vendor_id: vendorId, product_id: productId };
      if (targetKey(candidate) === currentKey) continue;
      if (deletedVendor !== null && vendorId === deletedVendor) continue;
      const productClass = text(product.product_class);
      const sameClass = currentClass !== null && productClass === currentClass;
      out.push({
        label: `${vendorId}/${productId}${productClass ? ` (${productClass})` : ""}`,
        target: candidate,
        group: currentClass === null ? null : sameClass ? `same class (${currentClass})` : "other classes",
      });
    }
    // Same class first; the order within a group is the document's.
    return [
      ...out.filter((c) => c.group === null || c.group.startsWith("same class")),
      ...out.filter((c) => c.group === "other classes"),
    ];
  }

  // Every other kind is addressed by one id of its own. An id inside a
  // profile is looked for in that profile; any other in the whole draft.
  const scope =
    "pipeline_profile_id" in target && idField !== "pipeline_profile_id" &&
    reference.targetKind !== "intent" && reference.targetKind !== "demand"
      ? profileOf(doc, target.pipeline_profile_id)
      : doc;
  const known = knownValuesByKey(scope);
  const ids = new Set<string>(known[idField] ?? []);
  if (reference.targetKind === "intent") {
    // A trigger may also name an intent another profile forwards.
    for (const id of known.outgoing_intent_id ?? []) ids.add(id);
  }
  const out: RebindCandidate[] = [];
  for (const id of [...ids].sort()) {
    if (id === target[idField]) continue;
    out.push({ label: id, target: { [idField]: id }, group: null });
  }
  return out;
}

/** The candidates every list has, in the order of the first. */
export function commonCandidates(lists: RebindCandidate[][]): RebindCandidate[] {
  if (lists.length === 0) return [];
  const [first, ...rest] = lists;
  const keys = rest.map((list) => new Set(list.map((c) => targetKey(c.target))));
  return first.filter((c) => keys.every((set) => set.has(targetKey(c.target))));
}

/** The JSON text of a rebind map, as the dialog shows and sends it. */
export function rebindMapText(map: RebindMap): string {
  return Object.keys(map).length === 0 ? "" : JSON.stringify(map, null, 2);
}

/** Whether a value has the shape of a rebind target: id field -> id. */
export function isRebindTarget(value: unknown): value is RebindTarget {
  return (
    isRecord(value) &&
    Object.keys(value).length > 0 &&
    Object.values(value).every((id) => typeof id === "string")
  );
}

/** Read the rebind map the author sees. `error` says why the text is not one:
 *  it is not JSON, not an object, or an entry is not a target (a bare id is
 *  not one). Whether a target is valid is the service's answer. */
export function parseRebindMap(
  source: string,
): { map: RebindMap; error: null } | { map: null; error: string } {
  if (source.trim() === "") return { map: {}, error: null };
  let parsed: unknown;
  try {
    parsed = JSON.parse(source);
  } catch (exc) {
    return { map: null, error: `not valid JSON: ${exc instanceof Error ? exc.message : String(exc)}` };
  }
  if (!isRecord(parsed)) return { map: null, error: "the rebind map is a JSON object" };
  const map: RebindMap = {};
  for (const [path, target] of Object.entries(parsed)) {
    if (!isRebindTarget(target)) {
      return {
        map: null,
        error: `the target of ${path} is an object that carries the id of the new target, like {"product_id": "..."}; a bare id is not a target`,
      };
    }
    map[path] = target;
  }
  return { map, error: null };
}
