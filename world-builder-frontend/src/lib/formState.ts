// What a generated form holds while the author types, and how it becomes the
// arguments of an operation (spec 97 §Editor UI, ADR-0012 decision 26).
//
// The state is a tree with the shape of the argument schema: text as typed
// for every single input, rows for a list, key and value rows for a map, a
// present / absent flag for a group. `readForm` turns it into the arguments:
// an empty input is "not given" and is not sent, an argument hidden by
// `x-when` or by an unchosen `x-choice` option is not sent.
//
// The only thing that stops a submit is JSON Schema: a `required` argument
// that is not given, and text that cannot be read as the declared type.
// Everything the annotations add (`x-required`, a required money fact,
// `x-any-of`, a required choice) is a warning: the form marks it and names
// it, and the operation keeps the refusal.

import {
  anyOfMarks,
  choiceSubject,
  choicesOf,
  conditionHoldsFor,
  controlOf,
  isEmptyValue,
  isFlagOption,
  scopesOf,
  type Control,
  type SchemaFrame,
} from "./catalogSchema";
import type {
  ArgumentSchema,
  ChoiceMark,
  ChoiceOption,
  ConditionMark,
  RefMark,
} from "./editorTypes";

// ------------------------------------------------------------------- state

export interface RowState {
  /** Stable for the life of the row: the React key and the input ids. */
  id: number;
  state: FieldState;
}

export interface MapRowState {
  id: number;
  key: FieldState;
  value: FieldState;
}

export interface TextState {
  kind: "text";
  text: string;
}
export interface MoneyState {
  kind: "money";
  amount: string;
  currency: string;
}
export interface MultiState {
  kind: "multi";
  selected: string[];
}
export interface RowsState {
  kind: "rows";
  rows: RowState[];
  /** With no row: the author sends the list all the same, empty. A list
   *  with no row and without this is "not given". */
  empty?: boolean;
}
export interface GroupState {
  kind: "group";
  /** False for an optional group the author has not added: nothing is sent. */
  present: boolean;
  fields: Record<string, FieldState>;
  /** The chosen option label of each `x-choice` of the object ("" for none). */
  choices: string[];
}
export interface MapState {
  kind: "map";
  /** One row per key. A fixed key of the map (`properties`) has a row once
   *  something is typed under it; it is shown with or without one. */
  rows: MapRowState[];
}
/** A schema the catalog gives no control: the value the form was opened with
 *  is kept and sent back unchanged. */
export interface OpaqueState {
  kind: "opaque";
  value: unknown;
}

export type FieldState =
  | TextState
  | MoneyState
  | MultiState
  | RowsState
  | GroupState
  | MapState
  | OpaqueState;

/** An object schema: a group, or the arguments of a catalog entry. */
export interface ObjectSchema {
  properties?: Record<string, ArgumentSchema>;
  required?: string[];
  "x-choice"?: ChoiceMark[];
  "x-any-of"?: ArgumentSchema["x-any-of"];
  "x-shape"?: string;
}

let nextRowId = 1;
function rowId(): number {
  nextRowId += 1;
  return nextRowId;
}

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function given(value: unknown): boolean {
  return value !== undefined && value !== null;
}

/** The state of a group with nothing typed. */
export function emptyGroup(schema: ObjectSchema, present: boolean): GroupState {
  const required = new Set(schema.required ?? []);
  const fields: Record<string, FieldState> = {};
  for (const [key, sub] of Object.entries(schema.properties ?? {})) {
    fields[key] = emptyState(sub, required.has(key));
  }
  return { kind: "group", present, fields, choices: choicesOf(schema).map(() => "") };
}

/** The state of a schema with nothing typed. `present` says whether a group
 *  starts as added (a required group, a row, a map value). */
export function emptyState(schema: ArgumentSchema, present = false): FieldState {
  switch (controlOf(schema)) {
    case "group":
      return emptyGroup(schema, present);
    case "map":
      return { kind: "map", rows: [] };
    case "rows":
      return { kind: "rows", rows: [] };
    case "multi-select":
      return { kind: "multi", selected: [] };
    case "money":
      return { kind: "money", amount: "", currency: "" };
    case "?":
      return { kind: "opaque", value: undefined };
    default:
      return { kind: "text", text: "" };
  }
}

/** The schema of the value under `key` of a map: the fixed key's own, or the
 *  one every authored key takes. */
export function mapValueSchema(schema: ArgumentSchema, key: string): ArgumentSchema {
  return schema.properties?.[key] ?? (schema.additionalProperties as ArgumentSchema);
}

/** The state a schema's control holds. A state made for another shape (a row
 *  whose key became a fixed key of another shape) starts again, empty. */
export function conform(schema: ArgumentSchema, state: FieldState | undefined, present = true): FieldState {
  if (!state) return emptyState(schema, present);
  const control = controlOf(schema);
  const kind =
    control === "group"
      ? "group"
      : control === "map"
        ? "map"
        : control === "rows"
          ? "rows"
          : control === "multi-select"
            ? "multi"
            : control === "money"
              ? "money"
              : control === "?"
                ? "opaque"
                : "text";
  return state.kind === kind ? state : emptyState(schema, present);
}

function chosenLabels(schema: ObjectSchema, value: Record<string, unknown>): string[] {
  // A flag option is chosen by `true`; `false` is the same as leaving it out.
  const has = (key: string) => given(value[key]) && value[key] !== false;
  return choicesOf(schema).map((choice) => {
    const named = new Set(choice.options.flatMap((o) => [...o.keys, ...(o.with ?? [])]));
    const held = [...named].filter(has);
    const matching = choice.options.filter((option) => option.keys.some(has));
    // The alternative that accounts for everything the value holds: a product
    // with its vendor is the product alternative, not the vendor one.
    const covering = matching.find((option) =>
      held.every((key) => option.keys.includes(key) || (option.with ?? []).includes(key)),
    );
    const hit = covering ?? matching[0];
    return hit ? hit.label : "";
  });
}

/** The state of a group that starts from a value. */
export function groupFromValue(schema: ObjectSchema, value: unknown, present: boolean): GroupState {
  if (!isObject(value)) return emptyGroup(schema, present);
  const required = new Set(schema.required ?? []);
  const fields: Record<string, FieldState> = {};
  for (const [key, sub] of Object.entries(schema.properties ?? {})) {
    fields[key] = stateFromValue(sub, value[key], required.has(key));
  }
  return { kind: "group", present: true, fields, choices: chosenLabels(schema, value) };
}

/** The state of a schema that starts from a value: an argument a graph
 *  action prefilled, the arguments of a refused call, a candidate. */
export function stateFromValue(schema: ArgumentSchema, value: unknown, present = false): FieldState {
  if (!given(value)) return emptyState(schema, present);
  const control = controlOf(schema);
  switch (control) {
    case "group":
      return groupFromValue(schema, value, true);
    case "map": {
      const source = isObject(value) ? value : {};
      const rows: MapRowState[] = [];
      for (const [key, sub] of Object.entries(source)) {
        if (!given(sub)) continue;
        rows.push({
          id: rowId(),
          key: { kind: "text", text: key },
          value: stateFromValue(mapValueSchema(schema, key), sub, true),
        });
      }
      return { kind: "map", rows };
    }
    case "rows": {
      const items = schema.items as ArgumentSchema;
      const list = Array.isArray(value) ? value : [];
      const rows = list.filter(given).map((item) => ({ id: rowId(), state: stateFromValue(items, item, true) }));
      // A list given empty stays an empty list, not "not given".
      return { kind: "rows", rows, empty: Array.isArray(value) && rows.length === 0 };
    }
    case "multi-select":
      return { kind: "multi", selected: Array.isArray(value) ? value.map((v) => String(v)) : [] };
    case "money": {
      if (isObject(value)) {
        return {
          kind: "money",
          amount: given(value.amount) ? String(value.amount) : "",
          currency: typeof value.currency === "string" ? value.currency : "",
        };
      }
      return { kind: "money", amount: String(value), currency: "" };
    }
    case "json":
      return { kind: "text", text: JSON.stringify(value, null, 2) };
    case "?":
      return { kind: "opaque", value };
    default:
      return { kind: "text", text: String(value) };
  }
}

/** A new, empty row of a list. */
export function newRow(schema: ArgumentSchema): RowState {
  return { id: rowId(), state: emptyState(schema.items as ArgumentSchema, true) };
}

/** A new row of a map, with the key given or still to type. */
export function newMapRow(schema: ArgumentSchema, key = ""): MapRowState {
  return {
    id: rowId(),
    key: { kind: "text", text: key },
    value: emptyState(mapValueSchema(schema, key), true),
  };
}

/** The key typed in a row of a map. */
export function rowKey(row: MapRowState): string {
  return row.key.kind === "text" ? row.key.text.trim() : "";
}

// ------------------------------------------------------- lookups in the form

/** One enclosing object of a field, as the form holds it: its properties
 *  and what is typed in them. An argument name in an annotation is looked up
 *  in the innermost frame that has it (catalog contract §3.1). */
export interface RuntimeFrame {
  properties: SchemaFrame;
  fields: Record<string, FieldState>;
  choices: ChoiceMark[];
  chosen: string[];
}

export function groupFrame(schema: ObjectSchema, state: GroupState): RuntimeFrame {
  return {
    properties: schema.properties ?? {},
    fields: state.fields,
    choices: choicesOf(schema),
    chosen: state.choices,
  };
}

// One `fields` object per map state, so the lookups in progress (below) know
// two frames of the same map as one.
const mapFields = new WeakMap<MapState, Record<string, FieldState>>();

/** A map counts as the object that holds its fixed keys. */
export function mapFrame(schema: ArgumentSchema, state: MapState): RuntimeFrame {
  const properties = schema.properties ?? {};
  let fields = mapFields.get(state);
  if (!fields) {
    fields = {};
    for (const row of state.rows) {
      const key = rowKey(row);
      if (key in properties && !(key in fields)) fields[key] = conform(properties[key], row.value);
    }
    for (const [key, sub] of Object.entries(properties)) {
      if (!(key in fields)) fields[key] = emptyState(sub, true);
    }
    mapFields.set(state, fields);
  }
  return { properties, fields, choices: [], chosen: [] };
}

/** The rows of a map as the form shows them: the row of each fixed key that
 *  is shown, and the authored rows with the path segment of each. A second
 *  row under one key is an authored row of its own, so it can be seen and
 *  removed.
 *
 *  `typing` is the id of the row whose key the author is typing: it stays an
 *  authored row whatever its key reads at the moment, so a key that begins
 *  with the name of a fixed key (`default_dining`) can be typed. The row
 *  becomes the fixed row when the key input is left with exactly that name.
 *  What the form sends is read without it: a row under a fixed key's name is
 *  that key's value. */
export function mapRows(
  schema: ArgumentSchema,
  state: MapState,
  frames: RuntimeFrame[],
  typing: number | null = null,
): { fixed: string[]; fixedRows: Record<string, MapRowState>; authored: MapRowState[]; segments: string[] } {
  const fixed = activeFixedKeys(schema, frames);
  const fixedRows: Record<string, MapRowState> = {};
  const authored: MapRowState[] = [];
  const segments: string[] = [];
  const seen = new Set<string>();
  for (const row of state.rows) {
    const key = rowKey(row);
    if (fixed.includes(key) && !(key in fixedRows) && row.id !== typing) {
      fixedRows[key] = row;
      continue;
    }
    const n = authored.length + 1;
    segments.push(key === "" ? `#${n}` : seen.has(key) || fixed.includes(key) ? `${key}#${n}` : key);
    seen.add(key);
    authored.push(row);
  }
  return { fixed, fixedRows, authored, segments };
}

/** The fixed keys of a map that are shown: a fixed key with `x-when` is a
 *  fixed row only while the condition holds; otherwise the name is an
 *  ordinary authored key. `frames` end with the map's own frame. */
export function activeFixedKeys(schema: ArgumentSchema, frames: RuntimeFrame[]): string[] {
  return Object.keys(schema.properties ?? {}).filter((key) => isActive(frames, key));
}

/** The option of a choice the author chose, if any. */
export function chosenOption(choice: ChoiceMark, label: string | undefined): ChoiceOption | null {
  if (!label) return null;
  return choice.options.find((option) => option.label === label) ?? null;
}

/** Whether a choice of the frame leaves `key` out: the key belongs to an
 *  option, and the chosen option neither gives it nor lets it accompany. */
function excludedByChoice(frame: RuntimeFrame, key: string): boolean {
  for (let i = 0; i < frame.choices.length; i += 1) {
    const choice = frame.choices[i];
    const named = choice.options.some((o) => o.keys.includes(key) || (o.with ?? []).includes(key));
    if (!named) continue;
    const chosen = chosenOption(choice, frame.chosen[i]);
    if (!chosen) return true;
    if (!chosen.keys.includes(key) && !(chosen.with ?? []).includes(key)) return true;
  }
  return false;
}

// A condition may name an argument whose own condition names the first one,
// or the group the conditioned field is in. The lookups are synchronous, so
// the ones in progress are remembered: a lookup that is asked again from the
// same object while it is being answered has no value, and a counter bounds
// what is left.
let lookupDepth = 0;
const MAX_LOOKUP_DEPTH = 12;
const lookupsInProgress = new WeakMap<object, Set<string>>();

/** Run `answer` for the lookup of `name` from `frames`, unless that same
 *  lookup is already being answered. */
function guarded<T>(frames: RuntimeFrame[], name: string, none: T, answer: () => T): T {
  const frame = frames[frames.length - 1];
  if (!frame || lookupDepth >= MAX_LOOKUP_DEPTH) return none;
  let names = lookupsInProgress.get(frame.fields);
  if (!names) {
    names = new Set();
    lookupsInProgress.set(frame.fields, names);
  }
  if (names.has(name)) return none;
  names.add(name);
  lookupDepth += 1;
  try {
    return answer();
  } finally {
    lookupDepth -= 1;
    names.delete(name);
  }
}

/** Whether `key` of the innermost frame is shown and sent: its `x-when`
 *  holds and no choice leaves it out. */
export function isActive(frames: RuntimeFrame[], key: string): boolean {
  const frame = frames[frames.length - 1];
  if (!frame || !(key in frame.properties)) return false;
  if (excludedByChoice(frame, key)) return false;
  const when = frame.properties[key]?.["x-when"];
  return when === undefined || holds(when, frames);
}

/** Whether a condition of `x-when` / `x-required` / `when` holds for what is
 *  typed: the bare `true` always holds; otherwise every named argument holds
 *  one of the listed values (`true`: any value; `false`: none). An argument
 *  with no value yet, or one that is not shown, does not satisfy a list. The
 *  rule itself is `conditionHoldsFor` of lib/catalogSchema.ts, the same one
 *  that reads plain values. */
export function holds(condition: ConditionMark | boolean, frames: RuntimeFrame[]): boolean {
  return conditionHoldsFor(condition, (name) => lookup(frames, name));
}

/** Whether `x-required` marks the field required here. */
export function hintRequired(schema: ArgumentSchema, frames: RuntimeFrame[]): boolean {
  const mark = schema["x-required"];
  if (mark === true) return true;
  return isObject(mark) ? holds(mark as ConditionMark, frames) : false;
}

/** The field an argument name points at: its schema, its state, and the
 *  frames around it. Null when no enclosing object has it, or when it is not
 *  shown (hidden by a condition or a choice, or inside a group not added). */
function locate(
  frames: RuntimeFrame[],
  name: string,
): { schema: ArgumentSchema; state: FieldState; frames: RuntimeFrame[] } | null {
  const [head, ...rest] = name.split(".");
  for (let i = frames.length - 1; i >= 0; i -= 1) {
    if (!(head in frames[i].properties)) continue;
    let scope = frames.slice(0, i + 1);
    if (!isActive(scope, head)) return null;
    let schema: ArgumentSchema | undefined = frames[i].properties[head];
    let state: FieldState | undefined = frames[i].fields[head];
    for (const key of rest) {
      if (!schema || state?.kind !== "group" || !state.present) return null;
      scope = [...scope, groupFrame(schema, state)];
      if (!isActive(scope, key)) return null;
      schema = schema.properties?.[key];
      state = state.fields[key];
    }
    if (!schema || !state) return null;
    return { schema, state, frames: scope };
  }
  return null;
}

/** The current value of the argument an annotation names, or undefined when
 *  it has none. */
export function lookup(frames: RuntimeFrame[], name: string): unknown {
  return guarded(frames, name, undefined as unknown, () => {
    const found = locate(frames, name);
    if (!found) return undefined;
    const quiet: FormReport = { errors: {}, warnings: [] };
    const result = readField(found.schema, found.state, found.frames, name, quiet);
    return result.given ? result.value : undefined;
  });
}

/** The values the scopes of a reference mark read from the form: scope key
 *  -> the current value of the argument it names. */
export function scopeValues(mark: RefMark, frames: RuntimeFrame[]): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [scope, name] of Object.entries(scopesOf(mark))) {
    const value = lookup(frames, name);
    if (!isEmptyValue(value)) out[scope] = value;
  }
  return out;
}

/** What the author has typed in the map a mark names with `keys_of`: each
 *  key, in the order the form shows them, with a reading of the value given
 *  under it (undefined while nothing is). A fixed key counts once something
 *  is given under it; an authored row counts once its key is typed. */
function typedEntries(mark: RefMark, frames: RuntimeFrame[]): [string, () => unknown][] {
  const name = mark.keys_of;
  if (typeof name !== "string") return [];
  return guarded(frames, `keys of ${name}`, [] as [string, () => unknown][], () => {
    const found = locate(frames, name);
    if (!found || found.state.kind !== "map") return [];
    const inner = [...found.frames, mapFrame(found.schema, found.state)];
    const { fixed, fixedRows, authored } = mapRows(found.schema, found.state, inner);
    const out: [string, () => unknown][] = [];
    const quiet: FormReport = { errors: {}, warnings: [] };
    const valueOf = (key: string, row: MapRowState): unknown => {
      const sub = mapValueSchema(found.schema, key);
      const read = readField(sub, conform(sub, row.value), inner, key, quiet);
      return read.given && !isEmptyValue(read.value) ? read.value : undefined;
    };
    for (const key of fixed) {
      const row = fixedRows[key];
      if (!row) continue;
      const value = valueOf(key, row);
      if (value !== undefined) out.push([key, () => value]);
    }
    for (const row of authored) {
      const key = rowKey(row);
      if (key !== "" && !out.some(([held]) => held === key)) out.push([key, () => valueOf(key, row)]);
    }
    return out;
  });
}

/** The keys the author has typed in the map a mark names with `keys_of`. */
export function typedKeys(mark: RefMark, frames: RuntimeFrame[]): string[] {
  return typedEntries(mark, frames).map(([key]) => key);
}

/** The value given under each key typed in the map a mark names with
 *  `keys_of` (a key with nothing under it yet is not listed): what the form
 *  itself says about an id the picker offers beside the entries of the draft
 *  (lib/catalogSchema.ts `typedFieldsOf`). */
export function typedKeyValues(mark: RefMark, frames: RuntimeFrame[]): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [key, read] of typedEntries(mark, frames)) {
    const value = guarded(frames, `value of ${String(mark.keys_of)}.${key}`, undefined as unknown, read);
    if (value !== undefined) out[key] = value;
  }
  return out;
}

/** The vendor part of each product reference of an object: product key ->
 *  the key of the vendor argument marked `of` that product. The pair is one
 *  product picker that fills the vendor. */
export function vendorPairs(properties: SchemaFrame): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, schema] of Object.entries(properties)) {
    const of = schema?.["x-ref"]?.of;
    if (typeof of !== "string" || !(of in properties) || of === key) continue;
    if (!properties[of]?.["x-ref"]) continue;
    out[of] = key;
  }
  return out;
}

/** The picker an argument goes with: the key of a choice alternative that
 *  lists the argument in `with` and is itself a picker (a rule addressed by
 *  its trigger, with which of the rules that share it). */
export function accompaniedPicker(schema: ObjectSchema, key: string): string | null {
  const properties = schema.properties ?? {};
  for (const choice of choicesOf(schema)) {
    for (const option of choice.options) {
      if (!(option.with ?? []).includes(key)) continue;
      const owner = option.keys.find((k) => k !== key && controlOf(properties[k]) === "picker");
      if (owner !== undefined) return owner;
    }
  }
  return null;
}

/** The maps of an object that give a new id to each entry their key picker
 *  selects (a copy of each product of one vendor): map key -> the mark of
 *  its key picker. Such a map holds one row per selected entry. */
export function coveringMaps(properties: SchemaFrame): Record<string, RefMark> {
  const out: Record<string, RefMark> = {};
  for (const [key, schema] of Object.entries(properties)) {
    if (controlOf(schema) !== "map") continue;
    const mark = schema.propertyNames?.["x-ref"];
    const each = schema.additionalProperties;
    if (!mark || "keys_of" in mark || Object.keys(scopesOf(mark)).length === 0) continue;
    if (!isObject(each) || typeof each["x-new-id"] !== "string") continue;
    out[key] = mark;
  }
  return out;
}

/** Whether nothing is typed in a state. */
function untyped(state: FieldState): boolean {
  switch (state.kind) {
    case "text":
      return state.text.trim() === "";
    case "money":
      return state.amount.trim() === "" && state.currency.trim() === "";
    case "multi":
      return state.selected.length === 0;
    case "rows":
      return state.rows.length === 0 && !state.empty;
    case "map":
      return state.rows.length === 0;
    case "group":
      return !state.present || Object.values(state.fields).every(untyped);
    default:
      return !given(state.value);
  }
}

/** The map with one row per id of `ids`: a row for each id that has none is
 *  added, with its value still to type, and a row with no value whose key is
 *  not among the ids is dropped. A row the author typed a value in stays,
 *  whatever its key. The same state when nothing changes. */
export function coverMap(schema: ArgumentSchema, state: MapState, ids: string[]): MapState {
  const wanted = new Set(ids);
  const rows = state.rows.filter((row) => wanted.has(rowKey(row)) || !untyped(row.value));
  const held = new Set(rows.map(rowKey));
  const added = ids.filter((id, i) => !held.has(id) && ids.indexOf(id) === i).map((id) => newMapRow(schema, id));
  if (added.length === 0 && rows.length === state.rows.length) return state;
  return { ...state, rows: [...rows, ...added] };
}

// -------------------------------------------------------------------- paths

/** The dotted path of a field: the argument names from the top, a list index
 *  for a row, the authored key for a row of a map (`mapRows` gives the
 *  segment of a row whose key is empty or given twice). */
export function joinPath(prefix: string, segment: string | number): string {
  return prefix === "" ? String(segment) : `${prefix}.${segment}`;
}

// ------------------------------------------------------------------ reading

export type WarningKind = "required" | "money-fact" | "any-of" | "choice";

/** Something an annotation asks for that is not given. Named, not enforced. */
export interface FormWarning {
  path: string;
  kind: WarningKind;
  text: string;
}

export interface FormReport {
  /** Path -> why the form cannot be sent as typed. */
  errors: Record<string, string>;
  warnings: FormWarning[];
}

export type ReadResult = { given: false } | { given: true; value: unknown };

const NOT_GIVEN: ReadResult = { given: false };

const DECIMAL = /^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i;

/** The number a number box holds, or null when what is typed is not one.
 *  The box is a text input, so the text is whatever the author typed (`5e`,
 *  `3-`, `0,5`): it is read as a decimal number or reported, never dropped. */
export function parseNumber(typed: string): number | null {
  const text = typed.trim();
  if (!DECIMAL.test(text)) return null;
  const n = Number(text);
  return Number.isFinite(n) ? n : null;
}

function readText(schema: ArgumentSchema, control: Control, raw: string, path: string, report: FormReport): ReadResult {
  const text = raw.trim();
  if (text === "") return NOT_GIVEN;
  switch (control) {
    case "number":
    case "integer": {
      const n = parseNumber(text);
      if (n === null) {
        report.errors[path] = "not a number";
        return NOT_GIVEN;
      }
      if (control === "integer" && !Number.isInteger(n)) {
        report.errors[path] = "not a whole number";
        return NOT_GIVEN;
      }
      return { given: true, value: n };
    }
    case "boolean":
      return { given: true, value: text === "true" };
    case "select": {
      const option = (schema.enum ?? []).find((o) => String(o) === text);
      if (option === undefined) {
        report.errors[path] = "not one of the listed values";
        return NOT_GIVEN;
      }
      return { given: true, value: option };
    }
    case "json":
      try {
        return { given: true, value: JSON.parse(text) };
      } catch (exc) {
        report.errors[path] = `not valid JSON: ${exc instanceof Error ? exc.message : String(exc)}`;
        return NOT_GIVEN;
      }
    default:
      return { given: true, value: text };
  }
}

function readMoney(state: MoneyState, path: string, report: FormReport): ReadResult {
  const raw = state.amount.trim();
  const currency = state.currency.trim();
  if (raw === "") {
    if (currency !== "") report.errors[path] = "give an amount with the currency";
    return NOT_GIVEN;
  }
  const amount = parseNumber(raw);
  if (amount === null) {
    report.errors[path] = "not a number";
    return NOT_GIVEN;
  }
  return { given: true, value: currency === "" ? amount : { amount, currency } };
}

function mergeReport(into: FormReport, from: FormReport): void {
  Object.assign(into.errors, from.errors);
  into.warnings.push(...from.warnings);
}

/** Read the fields of an object. `frames` are the enclosing objects. */
export function readGroup(
  schema: ObjectSchema,
  state: GroupState,
  frames: RuntimeFrame[],
  path: string,
  report: FormReport,
): Record<string, unknown> {
  const properties = schema.properties ?? {};
  const required = new Set(schema.required ?? []);
  const inner = [...frames, groupFrame(schema, state)];
  const choices = choicesOf(schema);
  const chosen = choices.map((choice, i) => chosenOption(choice, state.choices[i]));
  const chosenKeys = new Set(chosen.flatMap((option) => option?.keys ?? []));
  const flags = new Set(
    chosen.flatMap((option) => (option && isFlagOption(option, properties) ? option.keys : [])),
  );
  const out: Record<string, unknown> = {};

  for (const [key, sub] of Object.entries(properties)) {
    if (!isActive(inner, key)) continue;
    const at = joinPath(path, key);
    if (flags.has(key)) {
      out[key] = true;
      continue;
    }
    const fieldState = state.fields[key] ?? emptyState(sub, required.has(key));
    const result = readField(sub, fieldState, inner, at, report);
    if (result.given) {
      out[key] = result.value;
      continue;
    }
    if (at in report.errors) continue;
    if (required.has(key)) {
      report.errors[at] = "required";
      continue;
    }
    const fact = sub["x-money-fact"];
    if (fact && fact.required === "always") {
      report.warnings.push({ path: at, kind: "money-fact", text: fact.amount });
    } else if (hintRequired(sub, inner)) {
      report.warnings.push({ path: at, kind: "required", text: "required here" });
    } else if (chosenKeys.has(key)) {
      report.warnings.push({ path: at, kind: "required", text: "given with the chosen alternative" });
    }
  }

  choices.forEach((choice, i) => {
    if (choice.required && !chosen[i]) {
      const subject = choiceSubject(choice, choices);
      report.warnings.push({
        path,
        kind: "choice",
        text: `${subject === "" ? "" : `${subject}: `}choose one of: ${choice.options.map((o) => o.label).join(", ")}`,
      });
    }
  });
  for (const mark of anyOfMarks(schema)) {
    if (mark.when !== undefined && !holds(mark.when, inner)) continue;
    const shown = mark.keys.filter((key) => key in properties && isActive(inner, key));
    if (shown.length > 0 && shown.every((key) => isEmptyValue(out[key]))) {
      report.warnings.push({ path, kind: "any-of", text: mark.text });
    }
  }
  return out;
}

/** Read one field. Not given: the argument is left out of the call. */
export function readField(
  schema: ArgumentSchema,
  state: FieldState,
  frames: RuntimeFrame[],
  path: string,
  report: FormReport,
): ReadResult {
  const control = controlOf(schema);
  switch (state.kind) {
    case "opaque":
      return given(state.value) ? { given: true, value: state.value } : NOT_GIVEN;
    case "money":
      return readMoney(state, path, report);
    case "multi": {
      const options = schema.items?.enum ?? [];
      const values = options.filter((o) => state.selected.includes(String(o)));
      return values.length > 0 ? { given: true, value: values } : NOT_GIVEN;
    }
    case "rows": {
      const items = schema.items as ArgumentSchema;
      const values: unknown[] = [];
      state.rows.forEach((row, i) => {
        const result = readField(items, row.state, frames, joinPath(path, i), report);
        if (result.given) values.push(result.value);
      });
      if (values.length > 0) return { given: true, value: values };
      return state.empty && state.rows.length === 0 ? { given: true, value: [] } : NOT_GIVEN;
    }
    case "map": {
      const inner = [...frames, mapFrame(schema, state)];
      const { fixed, fixedRows, authored, segments } = mapRows(schema, state, inner);
      const out: Record<string, unknown> = {};
      for (const key of fixed) {
        const sub = mapValueSchema(schema, key);
        const at = joinPath(path, key);
        const row = fixedRows[key];
        const own: FormReport = { errors: {}, warnings: [] };
        const result = row ? readField(sub, conform(sub, row.value), inner, at, own) : NOT_GIVEN;
        const typed = result.given && !isEmptyValue(result.value);
        const unreadable = Object.values(own.errors).some((why) => why !== "required");
        // A fixed key is always shown; it is sent once something is typed in it.
        if (typed || unreadable) {
          mergeReport(report, own);
          if (result.given) out[key] = result.value;
        } else if (hintRequired(sub, inner)) {
          report.warnings.push({ path: at, kind: "required", text: "required here" });
        }
      }
      const seen = new Set<string>(fixed);
      authored.forEach((row, i) => {
        const key = rowKey(row);
        const at = joinPath(path, segments[i]);
        const sub = mapValueSchema(schema, key);
        const own: FormReport = { errors: {}, warnings: [] };
        const result = readField(sub, conform(sub, row.value), inner, at, own);
        if (key === "") {
          // A row with nothing in it is not sent; a value needs its key.
          const typed = result.given && !isEmptyValue(result.value);
          const unreadable = Object.values(own.errors).some((why) => why !== "required");
          if (typed || unreadable) {
            mergeReport(report, own);
            report.errors[`${at}(key)`] = "give the key of this row, or remove the row";
          }
          return;
        }
        mergeReport(report, own);
        if (seen.has(key)) {
          report.errors[`${at}(key)`] = "this key is given twice";
          return;
        }
        seen.add(key);
        if (result.given) out[key] = result.value;
        else if (!(at in report.errors)) report.errors[at] = "give a value, or remove the row";
      });
      return Object.keys(out).length > 0 ? { given: true, value: out } : NOT_GIVEN;
    }
    case "group":
      if (!state.present) return NOT_GIVEN;
      return { given: true, value: readGroup(schema, state, frames, path, report) };
    default:
      return readText(schema, control, state.text, path, report);
  }
}

/** The arguments of an operation as typed, with what stops the submit and
 *  what is only named. */
export function readForm(
  schema: ObjectSchema,
  state: GroupState,
): { args: Record<string, unknown>; report: FormReport } {
  const report: FormReport = { errors: {}, warnings: [] };
  const args = readGroup(schema, state, [], "", report);
  return { args, report };
}

// --------------------------------------------------------- writing at a path

type Updater = (schema: ArgumentSchema, state: FieldState) => FieldState;

function chooseFor(schema: ObjectSchema, state: GroupState, key: string): string[] {
  return choicesOf(schema).map((choice, i) => {
    const current = chosenOption(choice, state.choices[i]);
    if (current && (current.keys.includes(key) || (current.with ?? []).includes(key))) {
      return current.label;
    }
    const owner = choice.options.find((o) => o.keys.includes(key));
    return owner ? owner.label : (state.choices[i] ?? "");
  });
}

function updateField(schema: ArgumentSchema, state: FieldState, segments: string[], update: Updater): FieldState {
  if (segments.length === 0) return update(schema, state);
  const [head, ...rest] = segments;
  if (state.kind === "group") return updateGroup(schema, state, segments, update);
  if (state.kind === "map") {
    const sub = mapValueSchema(schema, head);
    const index = state.rows.findIndex((row) => rowKey(row) === head);
    const rows = [...state.rows];
    // The row is added when the map does not have the key yet.
    const row = index >= 0 ? rows[index] : newMapRow(schema, head);
    const next = { ...row, value: updateField(sub, conform(sub, row.value), rest, update) };
    if (index >= 0) rows[index] = next;
    else rows.push(next);
    return { ...state, rows };
  }
  if (state.kind === "rows") {
    const index = Number(head);
    if (!Number.isInteger(index) || index < 0 || index > state.rows.length) return state;
    const items = schema.items as ArgumentSchema;
    const rows = [...state.rows];
    const row = index < rows.length ? rows[index] : newRow(schema);
    rows[index] = { ...row, state: updateField(items, row.state, rest, update) };
    return { ...state, rows };
  }
  return state;
}

function updateGroup(schema: ObjectSchema, state: GroupState, segments: string[], update: Updater): GroupState {
  const [head, ...rest] = segments;
  const sub = schema.properties?.[head];
  if (!sub) return state;
  const current = state.fields[head] ?? emptyState(sub, false);
  const opened = rest.length > 0 && current.kind === "group" ? { ...current, present: true } : current;
  return {
    ...state,
    // The field is shown: its group is added and its alternative chosen.
    present: true,
    choices: chooseFor(schema, state, head),
    fields: { ...state.fields, [head]: updateField(sub, opened, rest, update) },
  };
}

/** The form with the field at `path` replaced by `update`. Groups on the way
 *  are added, the alternative that holds the field is chosen, and a row of a
 *  map is added when its key is not there yet. A path the schema does not
 *  have changes nothing. */
export function updateAtPath(schema: ObjectSchema, state: GroupState, path: string, update: Updater): GroupState {
  const segments = path.split(".").filter((s) => s !== "");
  if (segments.length === 0) return state;
  return updateGroup(schema, state, segments, update);
}

/** The form with every field of `paths` shown, ready to type in. */
export function revealPaths(schema: ObjectSchema, state: GroupState, paths: string[]): GroupState {
  let next = state;
  for (const path of paths) {
    next = updateAtPath(schema, next, path, (_sub, current) =>
      current.kind === "group" ? { ...current, present: true } : current,
    );
  }
  return next;
}

/** The form with the field at `path` holding `value` (a candidate the author
 *  chose). */
export function setAtPath(schema: ObjectSchema, state: GroupState, path: string, value: unknown): GroupState {
  return updateAtPath(schema, state, path, (sub) => stateFromValue(sub, value, true));
}

/** Whether the field at `path` exists in the schema, read with the state
 *  (rows and map keys are followed where they exist). */
export function pathExists(schema: ObjectSchema, path: string): boolean {
  let current: ArgumentSchema | ObjectSchema | undefined = schema;
  for (const segment of path.split(".").filter((s) => s !== "")) {
    if (!current) return false;
    const control = current === schema ? "group" : controlOf(current as ArgumentSchema);
    if (control === "group") current = current.properties?.[segment];
    else if (control === "map") {
      const node = current as ArgumentSchema;
      current = node.properties?.[segment] ?? (node.additionalProperties as ArgumentSchema);
    } else if (control === "rows") current = (current as ArgumentSchema).items;
    else return false;
  }
  return current !== undefined;
}
