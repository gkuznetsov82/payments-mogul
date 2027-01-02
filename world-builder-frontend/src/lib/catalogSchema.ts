// The vocabulary of the operation catalog, as a generated form reads it
// (spec 97 §Editor UI, ADR-0012 decision 26).
//
// `GET /session/{id}/operations` publishes, beside the JSON Schema of every
// argument, form annotations (`x-...`) and `helpers.references`. This file
// is the reading of that vocabulary: which control a schema takes
// (`controlOf`), how an argument name in an annotation is looked up
// (`resolveSchema`), and which entries a picker offers (`offered`). The
// reference reading is the Python of tests/test_wb_catalog_shapes.py
// (`control_of`, `resolve`, `offered`); the three functions here mirror it and
// are tested against the same cases.
//
// One thing the page adds to that reading (ADR-0012 decision 38): a `where`
// narrows the entries of the draft, and a key typed in the same form
// (`keys_of`) is not an entry. The form knows what is typed under such a
// key, so a typed role whose selector names a product of another class than
// `where` asks for is left out too (`typedFieldsOf`); a typed key the form
// cannot tell anything about stays offered. Without what the form knows,
// `offered` is the reference reading.
//
// Nothing here knows an operation, a kit or an id: a schema the service adds
// gets its control from its shape and its annotations alone.

import type {
  AnyOfMark,
  ArgumentSchema,
  ChoiceMark,
  ChoiceOption,
  RefMark,
  ReferenceEntry,
  ReferenceIndex,
} from "./editorTypes";

/** The control a schema takes. `?` is a schema the catalog gives no control:
 *  a bare object, a bare array or an untyped value. */
export type Control =
  | "json"
  | "money"
  | "text"
  | "picker"
  | "select"
  | "number"
  | "integer"
  | "boolean"
  | "multi-select"
  | "rows"
  | "group"
  | "map"
  | "?";

/** The key of `helpers.references` that holds the context references. */
export const CONTEXT_ROLE = "context_role";

/** The keys of an `x-ref` that are not scopes. Every other key names the
 *  argument whose value narrows the entries, and the entry field it is
 *  compared with. */
const REF_OPTIONS = new Set(["kind", "classes", "where", "context", "also", "keys_of", "of"]);

/** The entity kinds `helpers.suggested_ids` has an unused id for, by the key
 *  it is published under. */
const SUGGESTED_ID_KEYS: Record<string, string> = {
  vendor: "vendor_id",
  product: "product_id",
  pop: "pop_id",
  profile: "pipeline_profile_id",
};

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function hasKeys(value: unknown): value is Record<string, unknown> {
  return isObject(value) && Object.keys(value).length > 0;
}

/** The money forms of the registry: a number, or a closed `{amount, currency}`. */
export function isMoneyForms(schema: ArgumentSchema): boolean {
  const forms = schema.anyOf;
  if (!Array.isArray(forms) || forms.length !== 2) return false;
  const numbers = forms.filter((f) => f?.type === "number");
  const objects = forms.filter((f) => f?.type === "object");
  if (numbers.length !== 1 || objects.length !== 1) return false;
  const keys = Object.keys(objects[0].properties ?? {}).sort();
  return (
    keys.length === 2 &&
    keys[0] === "amount" &&
    keys[1] === "currency" &&
    objects[0].additionalProperties === false
  );
}

/** Text the document may hold as a number: exactly the two forms the
 *  registry writes, a string then an integer, with nothing else on either
 *  (the reference reading compares the list as a whole). */
export function isTextForms(schema: ArgumentSchema): boolean {
  const forms = schema.anyOf;
  if (!Array.isArray(forms) || forms.length !== 2) return false;
  const bare = (form: unknown, type: string) =>
    isObject(form) && Object.keys(form).length === 1 && form.type === type;
  return bare(forms[0], "string") && bare(forms[1], "integer");
}

/** Which control a schema takes (catalog contract §1). */
export function controlOf(schema: ArgumentSchema | null | undefined): Control {
  if (!isObject(schema)) return "?";
  if (schema["x-open-shape"] === true) return "json";
  if ("anyOf" in schema) {
    if (schema["x-shape"] === "money" && isMoneyForms(schema)) return "money";
    if (schema["x-shape"] === "text" && isTextForms(schema)) return "text";
    return "?";
  }
  const declared = schema.type;
  if (declared === "string") {
    if ("x-ref" in schema) return "picker";
    return "enum" in schema ? "select" : "text";
  }
  if (declared === "number" || declared === "integer" || declared === "boolean") return declared;
  if (declared === "array") {
    const items = schema.items;
    if (!hasKeys(items)) return "?";
    return items.type === "string" && "enum" in items ? "multi-select" : "rows";
  }
  if (declared === "object") {
    const each = schema.additionalProperties;
    if (each === false) return hasKeys(schema.properties) ? "group" : "?";
    if (hasKeys(each) && isObject(schema.propertyNames)) return "map";
  }
  return "?";
}

/** The `properties` of an object schema, or of the arguments of an entry. */
export type SchemaFrame = Record<string, ArgumentSchema>;

/** The schema of the argument an annotation names: looked up in the object
 *  that holds the annotated field, then in each enclosing object (`frames`,
 *  outermost first). A dotted name descends from the argument it starts with. */
export function resolveSchema(frames: SchemaFrame[], name: string): ArgumentSchema | null {
  const [head, ...rest] = name.split(".");
  for (let i = frames.length - 1; i >= 0; i -= 1) {
    const properties = frames[i];
    if (!(head in properties)) continue;
    let schema: ArgumentSchema | undefined = properties[head];
    for (const key of rest) {
      schema = schema !== null && typeof schema === "object" ? schema.properties?.[key] : undefined;
      if (schema === undefined || schema === null) return null;
    }
    return schema ?? null;
  }
  return null;
}

/** The scope keys of a reference mark: scope key -> the argument it names. */
export function scopesOf(mark: RefMark): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(mark)) {
    if (!REF_OPTIONS.has(key) && typeof value === "string") out[key] = value;
  }
  return out;
}

/** Whether an argument holds no value: not given, an empty string, or a
 *  list, group or map none of whose members holds one. `false` and `0` are
 *  values. */
export function isEmptyValue(value: unknown): boolean {
  if (value === undefined || value === null || value === "") return true;
  if (Array.isArray(value)) return value.every(isEmptyValue);
  if (isObject(value)) return Object.values(value).every(isEmptyValue);
  return false;
}

/** One enclosing object with what it holds: its `properties` and its values. */
export type ValueScope = [SchemaFrame, Record<string, unknown>];

/** The value of the argument a name in an annotation means. `scopes` are the
 *  enclosing objects, outermost first: the name is looked up where
 *  `resolveSchema` finds it. */
export function valueOf(scopes: ValueScope[], name: string): unknown {
  const [head, ...rest] = name.split(".");
  for (let i = scopes.length - 1; i >= 0; i -= 1) {
    const [properties, values] = scopes[i];
    if (!(head in properties)) continue;
    let value: unknown = isObject(values) ? values[head] : undefined;
    for (const key of rest) value = isObject(value) ? value[key] : undefined;
    return value;
  }
  return undefined;
}

/** Whether a condition (`x-when`, `x-required`, `when` of an `x-any-of`)
 *  holds for plain values. The form reads the same rule off what is typed
 *  (lib/formState.ts `holds`), where an argument that is not shown has no
 *  value. Here, for the values a form holds: every named argument has one of the
 *  listed values, or (`true` / `false`) holds any value / none. A missing
 *  value does not satisfy a list. */
export function conditionHolds(condition: unknown, scopes: ValueScope[]): boolean {
  return conditionHoldsFor(condition, (name) => valueOf(scopes, name));
}

/** The one rule of a condition, whatever the values are read from (`read`
 *  gives the value of the argument a name means): the bare `true` always
 *  holds; a mapping holds when every named argument has one of the listed
 *  values, or (`true` / `false`) holds any value / none. A missing value
 *  does not satisfy a list. Anything else does not hold. */
export function conditionHoldsFor(condition: unknown, read: (name: string) => unknown): boolean {
  if (condition === true) return true;
  if (!isObject(condition)) return false;
  for (const [name, wanted] of Object.entries(condition)) {
    const value = read(name);
    if (typeof wanted === "boolean") {
      if (isEmptyValue(value) === wanted) return false;
    } else if (!Array.isArray(wanted) || isEmptyValue(value) || !wanted.includes(value)) {
      return false;
    }
  }
  return true;
}

/** Every entry of the index an `x-ref` mark selects, given the values of the
 *  arguments its scopes name (scope key -> value; a missing value does not
 *  filter). Entries that share an id are all here, in the index's order. */
function selectedEntries(
  index: ReferenceIndex | null | undefined,
  mark: RefMark,
  values: Record<string, unknown>,
): ReferenceEntry[] {
  const out: ReferenceEntry[] = [];
  const scopes = Object.keys(scopesOf(mark));
  // On a mark with `keys_of` the argument names a role of a product the call
  // creates: nothing of the draft is offered before its scopes have a value.
  const unscoped = scopes.some((scope) => values[scope] === undefined || values[scope] === null || values[scope] === "");
  const entries = "keys_of" in mark && unscoped ? [] : (index?.[mark.kind] ?? []);
  for (const entry of entries) {
    if (!isObject(entry) || typeof entry.id !== "string") continue;
    if (mark.classes && !mark.classes.includes(entry.product_class as string)) continue;
    const where = isObject(mark.where) ? mark.where : {};
    if (Object.entries(where).some(([field, value]) => entry[field] !== value)) continue;
    let kept = true;
    for (const scope of scopes) {
      const value = values[scope];
      if (value === undefined || value === null || value === "") continue;
      const held = entry[scope];
      kept = kept && (Array.isArray(held) ? held.includes(value) : held === value);
    }
    if (kept) out.push(entry);
  }
  return out;
}

/** The entries of the index a picker offers for an `x-ref` mark, given the
 *  values of the arguments its scopes name (scope key -> value; a missing
 *  value does not filter). One entry per distinct id, in the index's order. */
export function offeredEntries(
  index: ReferenceIndex | null | undefined,
  mark: RefMark,
  values: Record<string, unknown> = {},
): ReferenceEntry[] {
  const seen = new Set<string>();
  return selectedEntries(index, mark, values).filter((entry) => {
    if (seen.has(entry.id)) return false;
    seen.add(entry.id);
    return true;
  });
}

/** The ids of the entries a mark selects once every one of its scopes has a
 *  value: the products of one vendor, the rules of one profile. Null while a
 *  scope has none (the picker then offers the whole draft, which is no such
 *  set), and for a mark without a scope. */
export function scopedIds(
  index: ReferenceIndex | null | undefined,
  mark: RefMark,
  values: Record<string, unknown> = {},
): string[] | null {
  const scopes = Object.keys(scopesOf(mark));
  if (scopes.length === 0 || scopes.some((scope) => isEmptyValue(values[scope]))) return null;
  return offeredEntries(index, mark, values).map((entry) => entry.id);
}

/** One of several entries that share an id, by the number that tells them apart. */
export interface NumberedOption {
  value: number;
  label: string;
}

/** The entries behind one id of a picker, when the index counts several of
 *  them (`count` above 1, as for the rules of a profile that share a
 *  trigger): one option per number, 0 to `count` - 1, labeled by the entry
 *  that carries that number in `field`, with its position in the list
 *  (`index`) when it has one. Empty when the id is not an entry, is one
 *  entry alone, or its entries do not carry `field`. */
export function numberedOptions(
  index: ReferenceIndex | null | undefined,
  mark: RefMark,
  values: Record<string, unknown>,
  id: unknown,
  field: string,
): NumberedOption[] {
  if (typeof id !== "string" || id === "") return [];
  const entries = selectedEntries(index, mark, values).filter((entry) => entry.id === id);
  if (!entries.some((entry) => typeof entry[field] === "number")) return [];
  const count = Math.max(0, ...entries.map((entry) => (typeof entry.count === "number" ? entry.count : 0)));
  if (!Number.isInteger(count) || count <= 1) return [];
  const out: NumberedOption[] = [];
  for (let value = 0; value < count; value += 1) {
    const entry = entries.find((candidate) => candidate[field] === value);
    const label = typeof entry?.label === "string" ? entry.label : id;
    out.push({ value, label: typeof entry?.index === "number" ? `${label} (position ${entry.index})` : label });
  }
  return out;
}

/** What the form itself says about the keys typed in the map a mark names
 *  with `keys_of`: typed key -> the entry fields that are known for it. A
 *  field that cannot be told from the form is not listed. */
export type TypedFields = Record<string, Record<string, unknown>>;

/** The entries of `kind` with this id, of that vendor when one is named. */
function entriesNamed(
  index: ReferenceIndex | null | undefined,
  kind: string,
  id: string,
  vendor: unknown,
): ReferenceEntry[] {
  return (index?.[kind] ?? []).filter(
    (entry) =>
      isObject(entry) &&
      entry.id === id &&
      (typeof vendor !== "string" || vendor === "" || entry.vendor === vendor),
  );
}

/** The fields of a role entry that a selector typed in the form decides, as
 *  the index computes them for the roles of the draft (`resolves_to_class`:
 *  the class of the product the selector names by `product_id`, of the vendor
 *  it names when it names one; null when it names no product that way).
 *  Nothing is said of a selector that names a product the draft does not
 *  have (an earlier operation of the batch may create it), or one whose
 *  entries disagree. */
function roleFieldsOf(index: ReferenceIndex | null | undefined, selector: unknown): Record<string, unknown> {
  if (!isObject(selector) || isEmptyValue(selector)) return {};
  const productId = selector.product_id;
  if (typeof productId !== "string" || productId === "") return { resolves_to_class: null };
  const classes = new Set(
    entriesNamed(index, "product", productId, selector.agent_id).map((entry) => entry.product_class),
  );
  if (classes.size !== 1) return {};
  const [only] = classes;
  return typeof only === "string" ? { resolves_to_class: only } : {};
}

/** What is known of each key typed in the map a mark names with `keys_of`,
 *  from the value the form holds under it (`typedValues`: key -> value). Only
 *  a role is read: its value is a role selector. */
export function typedFieldsOf(
  index: ReferenceIndex | null | undefined,
  mark: RefMark,
  typedValues: Record<string, unknown>,
): TypedFields {
  const out: TypedFields = {};
  if (mark.kind !== "role") return out;
  for (const [key, value] of Object.entries(typedValues)) out[key] = roleFieldsOf(index, value);
  return out;
}

/** Whether a key typed in the form can still be what a mark's `where` asks
 *  for: it is dropped only when the form shows a field of `where` with
 *  another value. What the form does not say does not drop it. */
function typedKeyKept(mark: RefMark, key: string, typedFields: TypedFields): boolean {
  const where = isObject(mark.where) ? mark.where : {};
  const known = typedFields[key] ?? {};
  return !Object.entries(where).some(([field, value]) => field in known && known[field] !== value);
}

/** The ids a picker offers for an `x-ref` mark: the entries its scopes
 *  select, then the context references, then the literal tokens, then the
 *  keys the author has typed in the map `keys_of` names. A typed key the
 *  form shows to be none of what `where` asks for (`typedFields`) is left
 *  out, as an entry of the draft would be. */
export function offered(
  index: ReferenceIndex | null | undefined,
  mark: RefMark,
  values: Record<string, unknown> = {},
  typedKeys: string[] = [],
  typedFields: TypedFields = {},
): string[] {
  const out = offeredEntries(index, mark, values).map((entry) => entry.id);
  if (mark.context) {
    for (const entry of index?.[CONTEXT_ROLE] ?? []) {
      if (isObject(entry) && typeof entry.id === "string") out.push(entry.id);
    }
  }
  out.push(...(Array.isArray(mark.also) ? mark.also : []));
  if ("keys_of" in mark) {
    for (const key of typedKeys) {
      if (!out.includes(key) && typedKeyKept(mark, key, typedFields)) out.push(key);
    }
  }
  return out;
}

/** One choice a picker shows. */
export interface PickerOption {
  id: string;
  label: string;
  /** What tells two entries apart: the vendor, the class, the profile. */
  detail: string;
  /** The index entry, when the option is one (not a token or a typed key). */
  entry: ReferenceEntry | null;
}

function detailOf(entry: ReferenceEntry): string {
  const parts: string[] = [];
  for (const field of ["vendor", "product", "product_class", "profile", "pop", "holder"]) {
    const value = entry[field];
    if (typeof value === "string" && value !== "") parts.push(value);
    else if (Array.isArray(value) && value.length > 0 && value.length <= 3) {
      parts.push(value.filter((v) => typeof v === "string").join(", "));
    }
  }
  return parts.join(" · ");
}

/** Everything a picker offers, in order: the entries the scopes select, the
 *  context references, the literal tokens, then the keys typed in the map
 *  the mark names with `keys_of` (without those `typedFields` shows to be
 *  none of what `where` asks for). Each id once. */
export function pickerOptions(
  index: ReferenceIndex | null | undefined,
  mark: RefMark,
  values: Record<string, unknown> = {},
  typedKeys: string[] = [],
  typedFields: TypedFields = {},
): PickerOption[] {
  const out: PickerOption[] = [];
  const seen = new Set<string>();
  const push = (option: PickerOption) => {
    if (option.id === "" || seen.has(option.id)) return;
    seen.add(option.id);
    out.push(option);
  };
  for (const entry of offeredEntries(index, mark, values)) {
    push({
      id: entry.id,
      label: typeof entry.label === "string" ? entry.label : entry.id,
      detail: detailOf(entry),
      entry,
    });
  }
  if (mark.context) {
    for (const entry of index?.[CONTEXT_ROLE] ?? []) {
      if (!isObject(entry) || typeof entry.id !== "string") continue;
      push({
        id: entry.id,
        label: typeof entry.label === "string" ? entry.label : entry.id,
        detail: "context reference",
        entry: null,
      });
    }
  }
  for (const token of Array.isArray(mark.also) ? mark.also : []) {
    if (typeof token === "string") push({ id: token, label: token, detail: "contract token", entry: null });
  }
  for (const key of typedKeys) {
    if (!typedKeyKept(mark, key, typedFields)) continue;
    push({ id: key, label: key, detail: "typed in this form", entry: null });
  }
  return out;
}

/** The unused id the catalog suggests for an `x-new-id` kind, if it has one.
 *  `taken` are the ids the form already holds: a form that creates several
 *  entities of one kind is offered a different id for each, by counting on
 *  from the suggestion (`vendor_1`, `vendor_2`, ...). */
export function suggestedIdFor(
  kind: string | undefined,
  suggestedIds: Record<string, string> | null | undefined,
  taken?: ReadonlySet<string>,
): string | null {
  if (!kind || !suggestedIds) return null;
  const key = SUGGESTED_ID_KEYS[kind];
  const value = key ? suggestedIds[key] : undefined;
  if (typeof value !== "string" || value === "") return null;
  if (!taken || !taken.has(value)) return value;
  const numbered = /^(.*?)(\d+)$/.exec(value);
  const stem = numbered ? numbered[1] : `${value}_`;
  let n = numbered ? Number(numbered[2]) : 1;
  for (let tries = 0; tries < 1000; tries += 1) {
    n += 1;
    if (!taken.has(`${stem}${n}`)) return `${stem}${n}`;
  }
  return null;
}

/** Every text a value holds, at any depth: the ids a form already names. */
export function textsOf(value: unknown, into: Set<string> = new Set()): Set<string> {
  if (typeof value === "string") into.add(value);
  else if (Array.isArray(value)) for (const item of value) textsOf(item, into);
  else if (isObject(value)) {
    for (const [key, item] of Object.entries(value)) {
      into.add(key);
      textsOf(item, into);
    }
  }
  return into;
}

/** The `x-choice` entries of an object schema (or of an entry's arguments). */
export function choicesOf(schema: { "x-choice"?: ChoiceMark[] } | null | undefined): ChoiceMark[] {
  const marks = schema?.["x-choice"];
  if (!Array.isArray(marks)) return [];
  return marks.filter((m) => isObject(m) && Array.isArray(m.options) && m.options.length > 0);
}

/** The `x-any-of` entries of an object schema (or of an entry's arguments). */
export function anyOfMarks(schema: { "x-any-of"?: AnyOfMark[] } | null | undefined): AnyOfMark[] {
  const marks = schema?.["x-any-of"];
  if (!Array.isArray(marks)) return [];
  return marks.filter((m) => isObject(m) && Array.isArray(m.keys) && m.keys.length > 0);
}

/** An option whose only key is a boolean has no control of its own: choosing
 *  it sends `true`. */
export function isFlagOption(option: ChoiceOption, properties: SchemaFrame): boolean {
  return option.keys.length === 1 && properties[option.keys[0]]?.type === "boolean";
}

/** What a choice is about, when its alternatives alone do not say: two
 *  choices of one object that offer the same alternatives (the source and
 *  the destination of a transfer, each "container / claim") are told apart
 *  by what the keys of each have in common (`source`, `destination`), or by
 *  their position when the keys share nothing. "" for a choice whose
 *  alternatives no other choice of the object repeats. */
export function choiceSubject(choice: ChoiceMark, all: ChoiceMark[]): string {
  const alternatives = (mark: ChoiceMark) => mark.options.map((o) => o.label).join(" / ");
  const mine = alternatives(choice);
  if (!all.some((other) => other !== choice && alternatives(other) === mine)) return "";
  const keys = choice.options.flatMap((option) => option.keys).map((key) => key.split("_"));
  const shared: string[] = [];
  for (let i = 0; keys.length > 0 && i < keys[0].length; i += 1) {
    if (!keys.every((words) => words[i] === keys[0][i])) break;
    shared.push(keys[0][i]);
  }
  return shared.length > 0 ? shared.join("_") : `choice ${all.indexOf(choice) + 1}`;
}

/** The alternatives of a choice as one text, after what the choice is about
 *  when that has to be said (`choiceSubject`). */
export function choiceAlternatives(choice: ChoiceMark, subject = ""): string {
  const alternatives = choice.options.map((o) => o.label).join(" / ");
  return subject === "" ? alternatives : `${subject}: ${alternatives}`;
}

/** The text a choice selector is labeled with. A role selector is "a choice
 *  of selector kind"; any other choice is named by its alternatives, after
 *  what it is about when another choice of the object has the same ones. */
export function choiceLabel(path: string, choice: ChoiceMark, shape?: string, subject = ""): string {
  if (shape === "role_selector") return `${path} selector kind`;
  const alternatives = choiceAlternatives(choice, subject);
  return path === "" ? alternatives : `${path}: ${alternatives}`;
}

/** A candidate of a kit refusal, as a short text: an id, or a role selector. */
export function candidateText(candidate: unknown): string {
  if (typeof candidate === "string") return candidate;
  if (isObject(candidate)) {
    if (candidate.local === true) return "local sink";
    const parts: string[] = [];
    if (typeof candidate.product_id === "string") parts.push(`product ${candidate.product_id}`);
    if (typeof candidate.agent_id === "string") parts.push(`vendor ${candidate.agent_id}`);
    if (parts.length > 0) return parts.join(", ");
  }
  return JSON.stringify(candidate);
}

/** A money fact an argument carries, with the dotted path of the argument. */
export interface MoneyFactAt {
  path: string;
  amount: string;
  required: string;
  condition?: string;
}

/** Every `x-money-fact` of an entry's arguments, at any depth: a group is
 *  followed by its fields, a list by `[]`, a map by `*`. */
export function moneyFactsOf(properties: SchemaFrame, prefix = ""): MoneyFactAt[] {
  const out: MoneyFactAt[] = [];
  const visit = (schema: ArgumentSchema | undefined, path: string, depth: number) => {
    if (!isObject(schema) || depth > 12) return;
    const fact = schema["x-money-fact"];
    if (isObject(fact) && typeof fact.amount === "string") {
      out.push({
        path,
        amount: fact.amount,
        required: String(fact.required),
        ...(typeof fact.condition === "string" ? { condition: fact.condition } : {}),
      });
    }
    for (const [key, sub] of Object.entries(schema.properties ?? {})) visit(sub, `${path}.${key}`, depth + 1);
    if (isObject(schema.items)) visit(schema.items, `${path}[]`, depth + 1);
    if (isObject(schema.additionalProperties)) visit(schema.additionalProperties, `${path}.*`, depth + 1);
  };
  for (const [key, schema] of Object.entries(properties)) visit(schema, prefix + key, 0);
  return out;
}
