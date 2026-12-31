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
// or `*` for every reference it does not name, to such a group. The dialog
// builds the map from one picker per reference; which field of the group a
// reference takes and what its picker offers are read from the catalog
// (`rebindShape`, `rebindField`, `rebindOptions`). A target chosen for every
// reference of a kind goes to the references of that kind only: under `*`
// where the kinds share no field of the group, by the path of each reference
// where they do (`rebindMapOf`).
//
// Nothing here validates. The reference list, the paths, their reasons and
// every refusal are the service's. A picker offers entries of the draft and
// takes a typed id too; the service decides whether a target is valid.

import type { PreviewState } from "../hooks/useEditorSession";
import {
  controlOf,
  isEmptyValue,
  pickerOptions,
  scopesOf,
  valueOf,
  type PickerOption,
  type SchemaFrame,
  type ValueScope,
} from "./catalogSchema";
import type {
  AlsoDeleted,
  ArgumentSchema,
  Catalog,
  OnReference,
  OperationCall,
  RebindMap,
  RebindTarget,
  ReferenceIndex,
  RefMark,
  Refusal,
} from "./editorTypes";
import { formatValue } from "./editorFormat";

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
// What the dialog needs to build `rebind_map`, read from the catalog. The
// entry of a delete publishes the map as one closed shape: a key is the path
// of a remaining reference, or `*` for every reference the map does not
// name; a value is a closed group of id fields, each a picker (`x-ref`) of
// one entity kind. A reference names an entity of one kind (`target_kind`),
// and the field of the group that takes its new target is the one whose
// `x-ref` has that kind. What a picker offers is the lookup of the generated
// forms (lib/catalogSchema.ts `pickerOptions`) over `helpers.references`: the
// scopes of the mark are read from the group, then from the arguments of the
// delete (catalog contract §3.1). Nothing here knows an operation or an id.

/** The key of `rebind_map` that gives one target to every reference the map
 *  does not name by its path. */
export const ALL_REFERENCES = "*";

/** The closed shape of `rebind_map` the catalog entry of a delete declares. */
export interface RebindShape {
  /** The arguments of the delete: where a scope of a mark is looked up when
   *  the target group does not have it. */
  arguments: SchemaFrame;
  /** The target group of a reference named by its path. */
  each: ArgumentSchema;
  /** The target group of `*`. */
  all: ArgumentSchema;
}

/** The shape of `rebind_map` for an operation, or null when its catalog
 *  entry publishes none (the operation takes no rebind). */
export function rebindShape(
  catalog: Catalog | null | undefined,
  op: string | null | undefined,
): RebindShape | null {
  if (!catalog || !op) return null;
  const entry = [...catalog.operations, ...catalog.kits].find((e) => e.name === op);
  const map = entry?.arguments.properties.rebind_map;
  if (!entry || !map || controlOf(map) !== "map") return null;
  const each = map.additionalProperties as ArgumentSchema;
  if (controlOf(each) !== "group") return null;
  const all = map.properties?.[ALL_REFERENCES];
  return {
    arguments: entry.arguments.properties,
    each,
    all: all && controlOf(all) === "group" ? all : each,
  };
}

/** The field of a target group that takes the new target of one kind of
 *  reference. */
export interface RebindField {
  /** The id field: `product_id`, `calendar_id`, `intent_id`, ... */
  name: string;
  schema: ArgumentSchema;
  mark: RefMark;
  /** Scope key of the mark -> the field of the same group a chosen entry
   *  fills with its own value (the vendor of a product). */
  fills: Record<string, string>;
}

/** The field of `group` a reference to an entity of `targetKind` is rebound
 *  through: the picker whose `x-ref` has that kind. Null when the group has
 *  none. */
export function rebindField(group: ArgumentSchema, targetKind: string | null): RebindField | null {
  if (targetKind === null) return null;
  const properties = group.properties ?? {};
  for (const [name, schema] of Object.entries(properties)) {
    const mark = schema?.["x-ref"];
    if (!mark || mark.kind !== targetKind || controlOf(schema) !== "picker") continue;
    const fills: Record<string, string> = {};
    for (const [scope, argument] of Object.entries(scopesOf(mark))) {
      if (argument !== name && argument in properties) fills[scope] = argument;
    }
    return { name, schema, mark, fills };
  }
  return null;
}

/** The own id of an entity key: its last field that is not `kind`. */
function ownId(key: Record<string, unknown>): string | null {
  const ids = Object.entries(key).filter(([field]) => field !== "kind");
  return ids.length > 0 ? text(ids[ids.length - 1][1]) : null;
}

/**
 * The targets a picker offers for `field`: the entries of the draft the mark
 * selects, as the generated forms look them up, without those a rebind cannot
 * point at. Left out are what the references name now (`current`: the key of
 * each reference the picker is for) and what goes with the deleted entity
 * (`deleted`: `details.target` of the refusal): an entry that carries the
 * deleted entity under the name of its kind, like the products of a deleted
 * vendor. The service checks every target all the same.
 */
export function rebindOptions(
  index: ReferenceIndex | null | undefined,
  shape: RebindShape,
  group: ArgumentSchema,
  field: RebindField,
  args: Record<string, unknown> | null | undefined,
  current: (Record<string, unknown> | null)[] = [],
  deleted: Record<string, unknown> | null = null,
): PickerOption[] {
  // A field of the group is not typed here (a chosen entry fills it), so it
  // narrows nothing; an argument of the delete does.
  const scopes: ValueScope[] = [
    [shape.arguments, args ?? {}],
    [group.properties ?? {}, {}],
  ];
  const values: Record<string, unknown> = {};
  for (const [scope, name] of Object.entries(scopesOf(field.mark))) {
    const value = valueOf(scopes, name);
    if (!isEmptyValue(value)) values[scope] = value;
  }
  const deletedKind = deleted ? text(deleted.kind) : null;
  const deletedId = deleted ? ownId(deleted) : null;
  return pickerOptions(index, field.mark, values).filter((option) => {
    const entry = option.entry;
    if (!entry) return true;
    if (deletedKind !== null && deletedId !== null && entry[deletedKind] === deletedId) return false;
    return !current.some(
      (key) =>
        key !== null &&
        key[field.name] === option.id &&
        Object.entries(field.fills).every(
          ([scope, argument]) => key[argument] === undefined || entry[scope] === key[argument],
        ),
    );
  });
}

/** The target an id typed or chosen in the picker of `field` stands for: the
 *  id under the field, and, when an entry was chosen, what it fills (the
 *  vendor of the chosen product). Null for no id. */
export function rebindTarget(
  field: RebindField,
  typed: string,
  option: PickerOption | null,
): RebindTarget | null {
  const id = typed.trim();
  if (id === "") return null;
  const target: RebindTarget = { [field.name]: id };
  if (option?.entry && option.id === id) {
    for (const [scope, argument] of Object.entries(field.fills)) {
      const value = option.entry[scope];
      if (typeof value === "string" && value !== "") target[argument] = value;
    }
  }
  return target;
}

/** One target chosen for every reference of a kind: the field it was chosen
 *  in, and the target. */
export interface RebindPart {
  field: string;
  target: RebindTarget;
}

/** One reference the dialog has a picker for: its path, the field of the
 *  target group it takes its target in, and the target chosen for it alone. */
export interface RebindEntry {
  path: string;
  field: string;
  target: RebindTarget | null;
}

/** Whether the references of a question can share the one target of `*`:
 *  `fields` are the fields they take their targets in. They can when the
 *  kinds write different fields of the target (a profile, an intent, a
 *  demand). They cannot when what one kind writes is also written by another:
 *  a chosen product fills `vendor_id` with its vendor, and a reference to the
 *  vendor takes `vendor_id`. Under one key, one of the two would be given
 *  the other's value. */
export function shareOneTarget(fields: RebindField[]): boolean {
  const written = (field: RebindField) => [field.name, ...Object.values(field.fills)];
  return !fields.some((a) =>
    fields.some((b) => b.name !== a.name && written(a).some((key) => written(b).includes(key))),
  );
}

/**
 * The `rebind_map` the dialog sends: what is chosen for each reference alone
 * (`entries`), and for every reference of a kind (`parts`, by the field the
 * target was chosen in).
 *
 * Where the kinds can share one target (`shareOneTarget` of `fields`), the
 * targets chosen for all go under `*`, each under its own field. Where they
 * cannot, there is no `*`: every reference without a target of its own gets
 * an entry by its path, with the target chosen for all in ITS field and
 * nothing of another kind's. A reference whose field has no target chosen for
 * all gets no entry: it has no target yet.
 */
export function rebindMapOf(entries: RebindEntry[], parts: RebindPart[], fields: RebindField[]): RebindMap {
  const each: Record<string, RebindTarget | null> = {};
  for (const entry of entries) each[entry.path] = entry.target;
  if (shareOneTarget(fields)) {
    const forAll: RebindTarget = {};
    for (const part of parts) Object.assign(forAll, part.target);
    return buildRebindMap(forAll, each);
  }
  for (const entry of entries) {
    if (entry.target && Object.keys(entry.target).length > 0) continue;
    each[entry.path] = parts.find((part) => part.field === entry.field)?.target ?? null;
  }
  return buildRebindMap({}, each);
}

/** The `rebind_map` of the closed shape: the target of `*` when one is
 *  chosen, then one entry per reference that has its own. */
export function buildRebindMap(
  forAll: RebindTarget,
  each: Record<string, RebindTarget | null | undefined>,
): RebindMap {
  const map: RebindMap = {};
  if (Object.keys(forAll).length > 0) map[ALL_REFERENCES] = forAll;
  for (const [path, target] of Object.entries(each)) {
    if (target && Object.keys(target).length > 0) map[path] = target;
  }
  return map;
}
