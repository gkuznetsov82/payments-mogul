// The controls of a generated form (spec 97 §Editor UI, ADR-0012 decision
// 26). `GroupFields` renders the fields of one object schema of the catalog;
// `Field` renders one schema with the control `controlOf` gives it:
//
//   group         a labeled group of fields; an optional one is added and
//                 removed as a whole
//   rows          repeatable rows, each the control of `items`; with no row
//                 the list is not given, unless it is sent as an empty list
//   multi-select  one checkbox per enum value
//   map           fixed keys always shown (a fixed key with `x-when` only
//                 while its condition holds), then key and value rows. A row
//                 whose key is typed as the name of a fixed key becomes that
//                 key's row when its key input is left, not while it is typed
//   picker        a combobox of the entries of the draft (`x-ref`); a product
//                 with its vendor part is one picker that fills the vendor
//   which one     a whole number that goes with a picker whose picked id
//                 several entries share (the rules of one trigger): a choice
//                 among them, 0 to count - 1
//   select        an enum; boolean: not set / true / false
//   money         an amount and an optional currency
//   text, number, integer
//   json          a textarea, only for a schema marked `x-open-shape`
//
// Beside the controls: the selector of each `x-choice`, the marks of
// `required`, `x-required`, `x-money-fact` and `x-any-of`, the unused id of
// an `x-new-id`, the hint of `x-from-document`, and the candidates a refused
// kit asks the author to choose from. A field hidden by `x-when` or by an
// unchosen alternative is not rendered and not sent.
//
// A map that gives a new id to each entry its key picker selects (the copy of
// each product of one vendor) has one row per entry as soon as the arguments
// that scope the picker have a value, and follows them when they change. A
// row the author typed a value in is never dropped.
//
// Every input has a label tied to it whose text is the dotted path of the
// argument (the part before the field's own name is not shown), has that
// path as its accessible name, and carries it as `data-arg-path`. No two
// controls of one form share a name: an option of a multi-select is
// "<path>: <value>", and two choices with the same alternatives say what
// each is about ("source: container / claim"). Nothing here names an
// operation, a kit or an id.
//
// Reusable outside OperationForm: wrap `GroupFields` (or one `Field`) in a
// `FormEnvContext.Provider`, hold the `GroupState` of lib/formState.ts, and
// read the arguments with `readForm`.

import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";

import {
  anyOfMarks,
  candidateText,
  choiceAlternatives,
  choiceLabel,
  choiceSubject,
  choicesOf,
  controlOf,
  isEmptyValue,
  isFlagOption,
  numberedOptions,
  offeredEntries,
  pickerOptions,
  scopedIds,
  scopesOf,
  suggestedIdFor,
  typedFieldsOf,
  type Control,
  type NumberedOption,
  type PickerOption,
} from "../../lib/catalogSchema";
import type { ArgumentSchema, ReferenceIndex } from "../../lib/editorTypes";
import {
  accompaniedPicker,
  chosenOption,
  conform,
  coverMap,
  coveringMaps,
  emptyState,
  groupFrame,
  hintRequired,
  holds,
  isActive,
  joinPath,
  lookup,
  mapFrame,
  mapRows,
  mapValueSchema,
  newMapRow,
  newRow,
  readField,
  rowKey,
  scopeValues,
  typedKeyValues,
  typedKeys,
  vendorPairs,
  type FieldState,
  type FormReport,
  type GroupState,
  type MapState,
  type ObjectSchema,
  type RowsState,
  type RuntimeFrame,
} from "../../lib/formState";
import { RefCombobox } from "./RefCombobox";

import "./schemaForm.css";

/** A field a refused preview names: the refusal's message, and the
 *  candidates to choose from when it lists any. */
export interface AskedField {
  message: string;
  candidates: unknown[] | null;
}

/** What every control of one form reads. */
export interface FormEnv {
  /** Prefix of the input ids of this form. */
  formId: string;
  /** `helpers.references`: what the pickers offer. */
  references: ReferenceIndex | null;
  /** `helpers.suggested_ids`: one unused id per entity kind. */
  suggestedIds: Record<string, string> | null;
  /** The ids the form, the draft and the queued batch already use: an unused
   *  id that is offered is none of them. */
  taken: ReadonlySet<string>;
  /** Path -> why the form could not be sent as typed. */
  errors: Record<string, string>;
  /** Path -> what a refused preview asks for there. */
  asked: Record<string, AskedField>;
  /** The author changed the field at `path`: its error is out of date. */
  touch: (path: string) => void;
  /** The author chose a candidate for the field at `path`. */
  chooseCandidate: (path: string, candidate: unknown) => void;
}

export const FormEnvContext = createContext<FormEnv>({
  formId: "form",
  references: null,
  suggestedIds: null,
  taken: new Set(),
  errors: {},
  asked: {},
  touch: () => {},
  chooseCandidate: () => {},
});

/** Why a field is marked required. Only `schema` stops a submit. */
export type RequiredBy = "schema" | "money-fact" | "hint" | "choice" | "asked";

const REQUIRED_TITLE: Record<RequiredBy, string> = {
  schema: "required",
  "money-fact": "a required money fact",
  hint: "required here",
  choice: "given with the chosen alternative",
  asked: "the preview was refused without it",
};

function typeHint(schema: ArgumentSchema, control: Control): string {
  switch (control) {
    case "picker":
      return `picker: ${schema["x-ref"]?.kind ?? "entry"}`;
    case "select":
      return "choice";
    case "multi-select":
      return "multi-select";
    case "rows":
      return "list";
    case "json":
      return "JSON (open shape)";
    case "text":
      if (schema["x-new-id"]) return `new ${schema["x-new-id"]} id`;
      return schema.format === "date" ? "date" : "text";
    case "integer":
      return "whole number";
    case "?":
      return "no control";
    default:
      return control;
  }
}

function domId(env: FormEnv, uid: string): string {
  return `${env.formId}-${uid}`;
}

/** The label text of a field is its dotted path; the part before its own
 *  name is there for a screen reader and a test, and not shown. */
function PathLabel({
  path,
  name,
  htmlFor,
  id,
}: {
  path: string;
  name: string;
  htmlFor?: string;
  id?: string;
}) {
  const prefix = path !== name && path.endsWith(name) ? path.slice(0, path.length - name.length) : "";
  const body = (
    <>
      {prefix && <span className="wb-sr-only">{prefix}</span>}
      <span className="wb-field-name">{name}</span>
    </>
  );
  return htmlFor ? (
    <label htmlFor={htmlFor} id={id} className="wb-field-path">
      {body}
    </label>
  ) : (
    <span id={id} className="wb-field-path">
      {body}
    </span>
  );
}

function Marks({ schema, required, path }: { schema: ArgumentSchema; required: RequiredBy | null; path: string }) {
  const fact = schema["x-money-fact"];
  return (
    <>
      {required && (
        <span className="wb-field-required" aria-hidden="true" title={REQUIRED_TITLE[required]}>
          {" "}
          *
        </span>
      )}
      {fact && (
        <span
          className={`wb-fact-tag${fact.required === "always" ? " wb-fact-required" : ""}`}
          data-testid={`money-fact-${path}`}
          data-required={fact.required}
          title={fact.amount}
        >
          {fact.required === "always" ? "required money fact" : "money fact"}
        </span>
      )}
    </>
  );
}

function Help({ schema, id }: { schema: ArgumentSchema; id: string }) {
  const fact = schema["x-money-fact"];
  const fromDocument = schema["x-from-document"];
  if (!schema.description && !fact && !fromDocument) return null;
  return (
    <div id={id} className="wb-field-helps">
      {schema.description && (
        <p className="wb-field-help">
          {schema.description}
          {schema.default !== undefined && <> Default: {JSON.stringify(schema.default)}.</>}
        </p>
      )}
      {fact && (
        <p className="wb-field-help wb-fact-help" data-testid="money-fact-text">
          {fact.required === "always"
            ? `Money fact the kit requires: ${fact.amount}. 0 is a value.`
            : `Money fact, required ${fact.condition ?? "in some cases"}: ${fact.amount}.`}
        </p>
      )}
      {fromDocument && (
        <p className="wb-field-help wb-from-document" data-testid="from-document">
          Left empty: {fromDocument}
        </p>
      )}
    </div>
  );
}

/** What a refused preview asks for at this field, with its candidates. */
function Asked({ path, current }: { path: string; current: unknown }) {
  const env = useContext(FormEnvContext);
  const asked = env.asked[path];
  if (!asked) return null;
  const held = JSON.stringify(current ?? null);
  return (
    <div className="wb-asked" data-testid={`asked-${path}`}>
      <p className="wb-field-error">{asked.message}</p>
      {asked.candidates && asked.candidates.length > 0 && (
        <div
          className="wb-candidates"
          role="group"
          aria-label={`Candidates for ${path}`}
          data-testid={`candidates-${path}`}
        >
          <span className="wb-muted">Choose one:</span>
          {asked.candidates.map((candidate, i) => (
            <button
              key={i}
              type="button"
              className="wb-candidate"
              data-testid={`candidate-${path}`}
              data-candidate={candidateText(candidate)}
              aria-pressed={JSON.stringify(candidate) === held}
              onClick={() => env.chooseCandidate(path, candidate)}
            >
              {candidateText(candidate)}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function ErrorLine({ path }: { path: string }) {
  const env = useContext(FormEnvContext);
  const error = env.errors[path];
  if (!error) return null;
  return (
    <p className="wb-field-error" role="alert" data-testid={`arg-error-${path}`}>
      {error}
    </p>
  );
}

/** The vendor part of a product reference, rendered inside the product's
 *  picker. */
interface PairedVendor {
  name: string;
  path: string;
  uid: string;
  schema: ArgumentSchema;
  state: FieldState;
  required: RequiredBy | null;
  onChange: (next: FieldState) => void;
}

export interface FieldProps {
  /** The field's own name: an argument, a list index, a key of a map. */
  name: string;
  /** Dotted path from the operation's arguments. */
  path: string;
  /** The same position with row ids in place of indices and keys; stable
   *  while the author types, so it makes the input ids. */
  uid: string;
  schema: ArgumentSchema;
  state: FieldState;
  /** `picked` is the entry when the author chose one from a picker's list. */
  onChange: (next: FieldState, picked?: PickerOption | null) => void;
  /** The enclosing objects, the one that holds this field last. */
  frames: RuntimeFrame[];
  required: RequiredBy | null;
  /** A group that is always there: a required group, a row, a value of a map. */
  fixed?: boolean;
  pair?: PairedVendor;
  /** Shown at the end of the label line (the remove button of a row). */
  trailing?: ReactNode;
  /** Label text other than the path (the key of a row of a map). */
  labelPath?: string;
  labelName?: string;
  /** For a whole number: the entries it chooses among, when the picker it
   *  goes with holds an id several entries share. */
  numbered?: NumberedOption[];
}

export function Field(props: FieldProps) {
  const { schema, state } = props;
  const control = controlOf(schema);
  if (state.kind === "group" && control === "group") return <GroupField {...props} state={state} />;
  if (state.kind === "rows" && control === "rows") return <RowsField {...props} state={state} />;
  if (state.kind === "map" && control === "map") return <MapField {...props} state={state} />;
  return <LeafField {...props} control={control} />;
}

function LeafField({
  name,
  path,
  uid,
  schema,
  state,
  onChange,
  frames,
  required,
  pair,
  trailing,
  labelPath,
  labelName,
  numbered,
  control,
}: FieldProps & { control: Control }) {
  const env = useContext(FormEnvContext);
  const inputId = domId(env, uid);
  const helpId = `${inputId}-help`;
  const error = env.errors[path];
  const asked = env.asked[path];
  const hasHelp = Boolean(schema.description || schema["x-money-fact"] || schema["x-from-document"]);
  const common = {
    "data-testid": `arg-${path}`,
    "data-arg-path": path,
    // The accessible name is the whole path, in one piece; the label shows
    // the field's own name.
    "aria-label": labelPath ?? path,
    "aria-invalid": error ? true : undefined,
    "aria-required": required ? true : undefined,
    "aria-describedby": hasHelp ? helpId : undefined,
  } as const;
  const text = state.kind === "text" ? state.text : "";
  const setText = (next: string, picked?: PickerOption | null) => {
    env.touch(path);
    onChange({ kind: "text", text: next }, picked);
  };
  const quiet: FormReport = { errors: {}, warnings: [] };
  const read = readField(schema, state, frames, path, quiet);
  const current = read.given ? read.value : undefined;
  const labelFor = control === "multi-select" || control === "?" ? undefined : inputId;
  const labelId = `${inputId}-label`;
  const suggestion =
    control === "text" && text === ""
      ? suggestedIdFor(schema["x-new-id"], env.suggestedIds, env.taken)
      : null;

  let body: ReactNode;
  if (state.kind === "opaque" || control === "?") {
    body = (
      <p className="wb-field-help wb-field-opaque" data-testid={`arg-${path}`} data-arg-path={path}>
        The catalog publishes no shape for this argument, so it has no control here.
        {current !== undefined && " The value the form was opened with is kept."}
      </p>
    );
  } else if (state.kind === "money") {
    body = (
      <span className="wb-field-money">
        <input
          {...common}
          id={inputId}
          type="text"
          inputMode="decimal"
          autoComplete="off"
          spellCheck={false}
          placeholder="amount"
          value={state.amount}
          onChange={(e) => {
            env.touch(path);
            onChange({ ...state, amount: e.target.value });
          }}
        />
        <input
          type="text"
          data-testid={`arg-${path}-currency`}
          data-arg-path={`${path}.currency`}
          aria-label={`${labelPath ?? path} currency`}
          placeholder="currency (optional)"
          maxLength={3}
          autoComplete="off"
          spellCheck={false}
          value={state.currency}
          onChange={(e) => {
            env.touch(path);
            onChange({ ...state, currency: e.target.value });
          }}
        />
      </span>
    );
  } else if (state.kind === "multi") {
    const options = schema.items?.enum ?? [];
    body = (
      <div
        className="wb-multi"
        role="group"
        data-testid={common["data-testid"]}
        data-arg-path={path}
        data-required={required ? "true" : "false"}
        aria-label={common["aria-label"]}
        aria-describedby={common["aria-describedby"]}
      >
        {options.map((option) => {
          const value = String(option);
          const checked = state.selected.includes(value);
          return (
            // The name of an option is the field and the value: a field that
            // lists other fields (`clear`) does not repeat their names.
            <label key={value} className="wb-multi-option">
              <input
                type="checkbox"
                data-testid={`arg-${path}-option-${value}`}
                data-option={value}
                checked={checked}
                onChange={() => {
                  env.touch(path);
                  onChange({
                    kind: "multi",
                    selected: checked ? state.selected.filter((v) => v !== value) : [...state.selected, value],
                  });
                }}
              />
              <span className="wb-sr-only">{labelPath ?? path}: </span>
              {value}
            </label>
          );
        })}
      </div>
    );
  } else if (control === "picker") {
    const mark = schema["x-ref"]!;
    const scopes = scopeValues(mark, frames);
    // A vendor narrows the products when it was chosen first. Once the
    // picker holds an entry of that very vendor (the pick itself filled the
    // vendor in), the vendor says nothing the product does not: the list is
    // whole again, so another product can be chosen from it.
    const vendorScope = pair
      ? Object.entries(scopesOf(mark)).find(([, argument]) => argument === pair.name)?.[0]
      : undefined;
    if (vendorScope !== undefined && scopes[vendorScope] !== undefined && text.trim() !== "") {
      const { [vendorScope]: vendor, ...others } = scopes;
      const held = offeredEntries(env.references, mark, others).find((entry) => entry.id === text.trim());
      const own = held?.[vendorScope];
      if (held && (Array.isArray(own) ? own.includes(vendor) : own === vendor)) delete scopes[vendorScope];
    }
    // A key typed in this form is offered beside the entries of the draft,
    // unless what is typed under it shows it is none of what `where` asks for.
    const typed = typedKeys(mark, frames);
    const options = pickerOptions(
      env.references,
      mark,
      scopes,
      typed,
      typed.length > 0 && mark.where ? typedFieldsOf(env.references, mark, typedKeyValues(mark, frames)) : {},
    );
    body = (
      <RefCombobox
        id={inputId}
        path={path}
        label={labelPath ?? path}
        value={text}
        options={options}
        onChange={(next, option) => setText(next, option)}
        inputProps={common}
      />
    );
  } else if (control === "select") {
    body = (
      <select {...common} id={inputId} value={text} onChange={(e) => setText(e.target.value)}>
        <option value="">(not set)</option>
        {(schema.enum ?? []).map((option) => (
          <option key={String(option)} value={String(option)}>
            {String(option)}
          </option>
        ))}
      </select>
    );
  } else if (control === "boolean") {
    body = (
      <select {...common} id={inputId} value={text} onChange={(e) => setText(e.target.value)}>
        <option value="">(not set)</option>
        <option value="true">true</option>
        <option value="false">false</option>
      </select>
    );
  } else if (control === "integer" && numbered && numbered.length > 0) {
    const held = text.trim();
    body = (
      <select
        {...common}
        id={inputId}
        data-numbered={numbered.length}
        value={text}
        onChange={(e) => setText(e.target.value)}
      >
        <option value="">(not set)</option>
        {numbered.map((option) => (
          <option key={option.value} value={String(option.value)}>
            {option.value}: {option.label}
          </option>
        ))}
        {held !== "" && !numbered.some((option) => String(option.value) === held) && (
          // What was typed before the entries were known is kept, and shown.
          <option value={text}>{held} (none of the {numbered.length})</option>
        )}
      </select>
    );
  } else if (control === "number" || control === "integer") {
    // A text input: what is typed is what is held, so text that is not a
    // number is reported ("not a number") and not read as an empty box.
    body = (
      <input
        {...common}
        id={inputId}
        type="text"
        inputMode={control === "integer" ? "numeric" : "decimal"}
        autoComplete="off"
        spellCheck={false}
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
    );
  } else if (control === "json") {
    // The one raw input: a value whose shape chapter 40 leaves open.
    body = (
      <textarea
        {...common}
        id={inputId}
        rows={4}
        spellCheck={false}
        placeholder="JSON"
        data-open-shape="true"
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
    );
  } else {
    body = (
      <input
        {...common}
        id={inputId}
        type="text"
        autoComplete="off"
        spellCheck={false}
        placeholder={schema.format === "date" ? "YYYY-MM-DD" : undefined}
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
    );
  }

  return (
    <div
      className={`wb-field${error ? " wb-field-invalid" : ""}${asked ? " wb-field-asked" : ""}`}
      data-testid={`field-${path}`}
      data-kind={control}
      data-required={required ? "true" : "false"}
      data-required-by={required ?? undefined}
    >
      <div className="wb-field-label">
        <PathLabel path={labelPath ?? path} name={labelName ?? name} htmlFor={labelFor} id={labelId} />
        <Marks schema={schema} required={required} path={path} />
        <span className="wb-field-type">
          {numbered && numbered.length > 0 ? `which of ${numbered.length}` : typeHint(schema, control)}
        </span>
        {trailing}
      </div>
      {body}
      {suggestion && (
        <button
          type="button"
          className="wb-field-suggest"
          data-testid={`suggest-${path}`}
          title="An id neither the draft nor the queued batch uses yet. Nothing is applied until you preview."
          onClick={() => setText(suggestion)}
        >
          unused id: {suggestion}
        </button>
      )}
      {pair && (
        <div className="wb-field-pair" data-testid={`pair-${path}`}>
          <Field
            name={pair.name}
            path={pair.path}
            uid={pair.uid}
            schema={pair.schema}
            state={pair.state}
            onChange={pair.onChange}
            frames={frames}
            required={pair.required}
          />
        </div>
      )}
      <Help schema={schema} id={helpId} />
      <Asked path={path} current={current} />
      <ErrorLine path={path} />
    </div>
  );
}

function GroupField({
  name,
  path,
  uid,
  schema,
  state,
  onChange,
  frames,
  required,
  fixed,
  trailing,
  labelPath,
  labelName,
}: FieldProps & { state: GroupState }) {
  const env = useContext(FormEnvContext);
  const id = domId(env, uid);
  const legendId = `${id}-legend`;
  const always = fixed || required === "schema";
  const present = always || state.present;
  const asked = env.asked[path];
  const quiet: FormReport = { errors: {}, warnings: [] };
  const read = present ? readField(schema, { ...state, present: true }, frames, path, quiet) : null;
  return (
    <div
      className={`wb-group${asked ? " wb-field-asked" : ""}`}
      role="group"
      aria-label={labelPath ?? path}
      data-testid={`field-${path}`}
      data-arg-path={path}
      data-kind="group"
      data-shape={schema["x-shape"]}
      data-present={present ? "true" : "false"}
      data-required={required ? "true" : "false"}
      data-required-by={required ?? undefined}
    >
      <div className="wb-field-label wb-group-head">
        <PathLabel path={labelPath ?? path} name={labelName ?? name} id={legendId} />
        <Marks schema={schema} required={required} path={path} />
        <span className="wb-field-type">
          {schema["x-shape"] === "role_selector" ? "role selector" : "group"}
        </span>
        {!always &&
          (present ? (
            <button
              type="button"
              className="wb-group-toggle"
              data-testid={`group-remove-${path}`}
              aria-label={`Remove ${path}`}
              title="Remove the whole group: nothing of it is sent"
              onClick={() => {
                env.touch(path);
                onChange(emptyState(schema, false));
              }}
            >
              Remove
            </button>
          ) : (
            <button
              type="button"
              className="wb-group-toggle"
              data-testid={`group-add-${path}`}
              aria-label={`Add ${path}`}
              onClick={() => {
                env.touch(path);
                onChange({ ...state, present: true });
              }}
            >
              Add
            </button>
          ))}
        {trailing}
      </div>
      <Help schema={schema} id={`${id}-help`} />
      <Asked path={path} current={read && read.given ? read.value : undefined} />
      {present && (
        <div className="wb-group-body">
          <GroupFields
            schema={schema}
            state={{ ...state, present: true }}
            onChange={onChange}
            frames={frames}
            path={path}
            uid={uid}
          />
        </div>
      )}
      <ErrorLine path={path} />
    </div>
  );
}

function RowsField({
  name,
  path,
  uid,
  schema,
  state,
  onChange,
  frames,
  required,
  trailing,
  labelPath,
  labelName,
}: FieldProps & { state: RowsState }) {
  const env = useContext(FormEnvContext);
  const id = domId(env, uid);
  const legendId = `${id}-legend`;
  const items = schema.items as ArgumentSchema;
  return (
    <div
      className={`wb-group wb-rows${env.asked[path] ? " wb-field-asked" : ""}`}
      role="group"
      aria-label={labelPath ?? path}
      data-testid={`field-${path}`}
      data-arg-path={path}
      data-kind="rows"
      data-count={state.rows.length}
      data-required={required ? "true" : "false"}
      data-required-by={required ?? undefined}
    >
      <div className="wb-field-label wb-group-head">
        <PathLabel path={labelPath ?? path} name={labelName ?? name} id={legendId} />
        <Marks schema={schema} required={required} path={path} />
        <span className="wb-field-type">
          list · {state.rows.length} row{state.rows.length === 1 ? "" : "s"}
        </span>
        {trailing}
      </div>
      <Help schema={schema} id={`${id}-help`} />
      <Asked path={path} current={undefined} />
      <div className="wb-group-body">
        {state.rows.map((row, i) => {
          const at = joinPath(path, i);
          return (
            <div key={row.id} className="wb-row" data-testid={`row-${at}`}>
              <Field
                name={String(i)}
                path={at}
                uid={`${uid}.r${row.id}`}
                schema={items}
                state={row.state}
                frames={frames}
                required={null}
                fixed
                onChange={(next) => {
                  env.touch(path);
                  onChange({
                    kind: "rows",
                    rows: state.rows.map((r) => (r.id === row.id ? { ...r, state: next } : r)),
                  });
                }}
                trailing={
                  <button
                    type="button"
                    className="wb-row-remove"
                    data-testid={`rows-remove-${at}`}
                    aria-label={`Remove ${at}`}
                    onClick={() => {
                      env.touch(path);
                      onChange({ kind: "rows", rows: state.rows.filter((r) => r.id !== row.id) });
                    }}
                  >
                    Remove
                  </button>
                }
              />
            </div>
          );
        })}
        <span className="wb-rows-foot">
          <button
            type="button"
            className="wb-rows-add"
            data-testid={`rows-add-${path}`}
            aria-label={`Add a row to ${path}`}
            onClick={() => {
              env.touch(path);
              onChange({ kind: "rows", rows: [...state.rows, newRow(schema)] });
            }}
          >
            Add row
          </button>
          {state.rows.length === 0 && (
            // No row is "not given". An empty list is a value of its own.
            <label className="wb-multi-option wb-rows-empty">
              <input
                type="checkbox"
                data-testid={`rows-empty-${path}`}
                aria-label={`Send ${path} as an empty list`}
                checked={state.empty === true}
                onChange={(e) => {
                  env.touch(path);
                  onChange({ kind: "rows", rows: [], empty: e.target.checked });
                }}
              />
              send as an empty list
            </label>
          )}
        </span>
      </div>
      <ErrorLine path={path} />
    </div>
  );
}

function MapField({
  name,
  path,
  uid,
  schema,
  state,
  onChange,
  frames,
  required,
  trailing,
  labelPath,
  labelName,
}: FieldProps & { state: MapState }) {
  const env = useContext(FormEnvContext);
  const id = domId(env, uid);
  const legendId = `${id}-legend`;
  const keySchema = schema.propertyNames as ArgumentSchema;
  const inner = [...frames, mapFrame(schema, state)];
  // The row whose key input has the focus. It stays where it is while its key
  // is typed: a key that begins with the name of a fixed key passes through
  // that name on the way.
  const [typing, setTyping] = useState<number | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  // A row that became the row of a fixed key as its key input was left for
  // another control of the same row: that control is gone with the row, so
  // the focus goes to the fixed key's first control, where the values now are.
  const focusFixed = useRef<string | null>(null);
  useEffect(() => {
    const key = focusFixed.current;
    if (key === null) return;
    focusFixed.current = null;
    const testId = `map-fixed-${joinPath(path, key)}`;
    const holder = Array.from(rootRef.current?.querySelectorAll<HTMLElement>(".wb-map-fixed") ?? []).find(
      (el) => el.getAttribute("data-testid") === testId,
    );
    holder?.querySelector<HTMLElement>("input, select, textarea")?.focus();
  });
  // A fixed key is a row of its own while its condition holds; a row typed
  // under that name is then that row, once its key input is left.
  const { fixed, fixedRows, authored, segments } = mapRows(schema, state, inner, typing);

  function setValue(key: string, next: FieldState) {
    const index = state.rows.findIndex((row) => rowKey(row) === key);
    const rows = [...state.rows];
    if (index >= 0) rows[index] = { ...rows[index], value: next };
    else rows.push({ ...newMapRow(schema, key), value: next });
    onChange({ kind: "map", rows });
  }

  return (
    <div
      ref={rootRef}
      className={`wb-group wb-map${env.asked[path] ? " wb-field-asked" : ""}`}
      role="group"
      aria-label={labelPath ?? path}
      data-testid={`field-${path}`}
      data-arg-path={path}
      data-kind="map"
      data-count={authored.length}
      data-required={required ? "true" : "false"}
      data-required-by={required ?? undefined}
    >
      <div className="wb-field-label wb-group-head">
        <PathLabel path={labelPath ?? path} name={labelName ?? name} id={legendId} />
        <Marks schema={schema} required={required} path={path} />
        <span className="wb-field-type">
          map · {authored.length} authored key{authored.length === 1 ? "" : "s"}
        </span>
        {trailing}
      </div>
      <Help schema={schema} id={`${id}-help`} />
      <Asked path={path} current={undefined} />
      <div className="wb-group-body">
        {fixed.map((key) => {
          const sub = mapValueSchema(schema, key);
          const at = joinPath(path, key);
          const row = fixedRows[key];
          return (
            <div key={`fixed-${key}`} className="wb-row wb-map-fixed" data-testid={`map-fixed-${at}`}>
              <Field
                name={key}
                path={at}
                uid={`${uid}.${key}`}
                schema={sub}
                state={conform(sub, row?.value)}
                frames={inner}
                required={
                  hintRequired(sub, inner)
                    ? "hint"
                    : env.asked[at] && !env.asked[at].candidates?.length
                      ? "asked"
                      : null
                }
                fixed
                onChange={(next) => {
                  env.touch(path);
                  setValue(key, next);
                }}
              />
            </div>
          );
        })}
        {authored.map((row, i) => {
          const at = joinPath(path, segments[i]);
          const keyPath = `${at}(key)`;
          const sub = mapValueSchema(schema, rowKey(row));
          const setRow = (patch: Partial<typeof row>) =>
            onChange({
              kind: "map",
              rows: state.rows.map((r) => (r.id === row.id ? { ...r, ...patch } : r)),
            });
          return (
            <div
              key={row.id}
              className="wb-row wb-map-row"
              data-testid={`map-row-${path}-${i}`}
              data-typing={typing === row.id ? "true" : undefined}
            >
              <div
                className="wb-map-key"
                onFocus={() => setTyping(row.id)}
                onBlur={(e) => {
                  const next = e.relatedTarget instanceof Node ? e.relatedTarget : null;
                  // Still inside the key's own controls (its list, Remove).
                  if (next && e.currentTarget.contains(next)) return;
                  const key = rowKey(row);
                  const folds = fixed.includes(key) && !(key in fixedRows);
                  if (folds && next && e.currentTarget.parentElement?.contains(next)) focusFixed.current = key;
                  setTyping((current) => (current === row.id ? null : current));
                }}
              >
              <Field
                name={`key ${i + 1}`}
                path={keyPath}
                uid={`${uid}.k${row.id}`}
                labelPath={`${path} key ${i + 1}`}
                labelName={`key ${i + 1}`}
                schema={keySchema}
                state={row.key}
                frames={frames}
                required="schema"
                onChange={(next) => {
                  env.touch(path);
                  setRow({ key: next });
                }}
                trailing={
                  <button
                    type="button"
                    className="wb-row-remove"
                    data-testid={`map-remove-${path}-${i}`}
                    aria-label={`Remove row ${i + 1} of ${path}`}
                    onClick={() => {
                      env.touch(path);
                      onChange({ kind: "map", rows: state.rows.filter((r) => r.id !== row.id) });
                    }}
                  >
                    Remove
                  </button>
                }
              />
              </div>
              <Field
                name={segments[i]}
                path={at}
                uid={`${uid}.m${row.id}`}
                schema={sub}
                state={conform(sub, row.value)}
                frames={inner}
                required={env.asked[at] && !env.asked[at].candidates?.length ? "asked" : null}
                fixed
                onChange={(next) => {
                  env.touch(path);
                  setRow({ value: next });
                }}
              />
            </div>
          );
        })}
        <button
          type="button"
          className="wb-rows-add"
          data-testid={`map-add-${path}`}
          aria-label={`Add a key to ${path}`}
          onClick={() => {
            env.touch(path);
            onChange({ kind: "map", rows: [...state.rows, newMapRow(schema)] });
          }}
        >
          Add key
        </button>
      </div>
      <ErrorLine path={path} />
    </div>
  );
}

export interface GroupFieldsProps {
  /** An object schema: a group, or the arguments of a catalog entry. */
  schema: ObjectSchema;
  state: GroupState;
  onChange: (next: GroupState) => void;
  /** The objects that enclose this one (not this one). */
  frames: RuntimeFrame[];
  /** Dotted path of this object ("" for the arguments of the operation). */
  path: string;
  uid: string;
}

/** The fields of one object: each shown key with its control, the selector
 *  of each choice before the first key it is about, and the notes of
 *  `x-any-of`. */
export function GroupFields({ schema, state, onChange, frames, path, uid }: GroupFieldsProps) {
  const env = useContext(FormEnvContext);
  const properties = schema.properties ?? {};
  const required = new Set(schema.required ?? []);
  const inner = [...frames, groupFrame(schema, state)];
  const keys = Object.keys(properties);

  const choices = choicesOf(schema);
  const chosen = choices.map((choice, i) => chosenOption(choice, state.choices[i]));
  const chosenKeys = new Set(chosen.flatMap((option) => option?.keys ?? []));
  const flagKeys = new Set(
    chosen.flatMap((option) => (option && isFlagOption(option, properties) ? option.keys : [])),
  );
  // Each selector goes before the first key any of its alternatives names.
  const selectorsAt = new Map<string, number[]>();
  const loose: number[] = [];
  choices.forEach((choice, i) => {
    const named = new Set(choice.options.flatMap((o) => [...o.keys, ...(o.with ?? [])]));
    const first = keys.find((key) => named.has(key));
    if (first === undefined) loose.push(i);
    else selectorsAt.set(first, [...(selectorsAt.get(first) ?? []), i]);
  });

  const vendorOf = vendorPairs(properties);
  const productOf = new Map(Object.entries(vendorOf).map(([product, vendor]) => [vendor, product]));

  function requiredBy(key: string, sub: ArgumentSchema): RequiredBy | null {
    if (required.has(key)) return "schema";
    if (sub["x-money-fact"]?.required === "always") return "money-fact";
    if (hintRequired(sub, inner)) return "hint";
    if (chosenKeys.has(key)) return "choice";
    const asked = env.asked[joinPath(path, key)];
    return asked && !(asked.candidates && asked.candidates.length > 0) ? "asked" : null;
  }

  function stateOf(key: string): FieldState {
    return state.fields[key] ?? emptyState(properties[key], required.has(key));
  }

  function setFields(patch: Record<string, FieldState>) {
    for (const key of Object.keys(patch)) env.touch(joinPath(path, key));
    onChange({ ...state, fields: { ...state.fields, ...patch } });
  }

  // A map that gives a new id to each entry its key picker selects has one
  // row per entry: when the form opens with the scoping arguments given and
  // the map empty, and whenever the selected entries change.
  const covering = coveringMaps(properties);
  const selected: Record<string, string[] | null> = {};
  for (const [key, mark] of Object.entries(covering)) {
    selected[key] = isActive(inner, key) ? scopedIds(env.references, mark, scopeValues(mark, inner)) : null;
  }
  const selectedText = JSON.stringify(selected);
  const covered = useRef<Record<string, string> | null>(null);
  useEffect(() => {
    const opening = covered.current === null;
    const before = covered.current ?? {};
    const patch: Record<string, FieldState> = {};
    const now: Record<string, string> = {};
    for (const [key, ids] of Object.entries(selected)) {
      now[key] = JSON.stringify(ids);
      if (before[key] === now[key]) continue;
      const sub = properties[key];
      const current = conform(sub, state.fields[key]);
      if (current.kind !== "map") continue;
      // Rows the form was opened with are the author's: nothing is added to them.
      if (opening && current.rows.length > 0) continue;
      const next = coverMap(sub, current, ids ?? []);
      if (next !== current) patch[key] = next;
    }
    covered.current = now;
    if (Object.keys(patch).length > 0) setFields(patch);
    // Only when the selected entries change: not on every keystroke, and not
    // after the author removed a row.
  }, [selectedText]);

  /** For a whole number that goes with a picker: the entries that share the
   *  picked id, when the index counts several. */
  function numberedFor(key: string, sub: ArgumentSchema): NumberedOption[] | undefined {
    if (controlOf(sub) !== "integer") return undefined;
    const owner = accompaniedPicker(schema, key);
    const mark = owner !== null && isActive(inner, owner) ? properties[owner]["x-ref"] : undefined;
    if (!owner || !mark) return undefined;
    const options = numberedOptions(env.references, mark, scopeValues(mark, inner), lookup(inner, owner), key);
    return options.length > 0 ? options : undefined;
  }

  /** A product picker with its vendor part: choosing an entry fills the
   *  vendor; typing another id drops a vendor that was the old entry's. */
  function setProduct(key: string, vendorKey: string, next: FieldState, picked?: PickerOption | null) {
    const vendor = picked?.entry?.vendor;
    if (typeof vendor === "string" && vendor !== "") {
      setFields({ [key]: next, [vendorKey]: { kind: "text", text: vendor } });
      return;
    }
    const before = stateOf(key);
    const vendorState = stateOf(vendorKey);
    const kind = properties[key]["x-ref"]?.kind;
    if (before.kind === "text" && vendorState.kind === "text" && vendorState.text !== "" && kind) {
      const old = (env.references?.[kind] ?? []).find((entry) => entry.id === before.text.trim());
      if (old && old.vendor === vendorState.text.trim()) {
        setFields({ [key]: next, [vendorKey]: { kind: "text", text: "" } });
        return;
      }
    }
    setFields({ [key]: next });
  }

  function selector(i: number): ReactNode {
    const choice = choices[i];
    const at = joinPath(path, i === 0 ? "(choice)" : `(choice ${i + 1})`);
    const inputId = `${domId(env, uid)}-choice${i}`;
    const option = chosen[i];
    // The label is the whole name; what is shown is its last part. Two
    // choices with the same alternatives are told apart by what each is
    // about (the source and the destination of a transfer).
    const subject = choiceSubject(choice, choices);
    const full = choiceLabel(path, choice, schema["x-shape"], subject);
    const short =
      schema["x-shape"] === "role_selector" ? "selector kind" : choiceAlternatives(choice, subject);
    const prefix = full.endsWith(short) ? full.slice(0, full.length - short.length) : "";
    return (
      <div
        key={`choice-${i}`}
        className="wb-field wb-choice"
        data-testid={`choice-${at}`}
        data-kind="choice"
        data-subject={subject === "" ? undefined : subject}
        data-required={choice.required ? "true" : "false"}
      >
        <div className="wb-field-label">
          <label htmlFor={inputId} className="wb-field-path">
            {prefix && <span className="wb-sr-only">{prefix}</span>}
            <span className="wb-field-name">{prefix ? short : full}</span>
          </label>
          {choice.required && (
            <span className="wb-field-required" aria-hidden="true" title="choose one">
              {" "}
              *
            </span>
          )}
          <span className="wb-field-type">one of</span>
        </div>
        <select
          id={inputId}
          data-testid={`arg-${at}`}
          data-arg-path={at}
          aria-label={full}
          aria-required={choice.required ? true : undefined}
          value={option ? option.label : ""}
          onChange={(e) => {
            env.touch(path);
            const next = [...choices.map((_, j) => state.choices[j] ?? "")];
            next[i] = e.target.value;
            onChange({ ...state, choices: next });
          }}
        >
          <option value="">{choice.required ? "(choose one)" : "(leave as it is)"}</option>
          {choice.options.map((o) => (
            <option key={o.label} value={o.label}>
              {o.label}
            </option>
          ))}
        </select>
        {option && isFlagOption(option, properties) && (
          <p className="wb-field-help" data-testid={`choice-flag-${at}`}>
            {properties[option.keys[0]]?.description ?? `Sends ${option.keys[0]}.`}
          </p>
        )}
      </div>
    );
  }

  const rendered: ReactNode[] = loose.map(selector);
  for (const key of keys) {
    for (const i of selectorsAt.get(key) ?? []) rendered.push(selector(i));
    if (!isActive(inner, key) || flagKeys.has(key)) continue;
    const sub = properties[key];
    const at = joinPath(path, key);
    // The vendor part of a product reference is rendered in that picker.
    const product = productOf.get(key);
    if (product !== undefined && isActive(inner, product) && !flagKeys.has(product)) continue;
    const vendorKey = vendorOf[key];
    const paired = vendorKey !== undefined && isActive(inner, vendorKey) && controlOf(sub) === "picker";
    rendered.push(
      <Field
        key={key}
        name={key}
        path={at}
        uid={joinPath(uid, key)}
        schema={sub}
        state={stateOf(key)}
        frames={inner}
        required={requiredBy(key, sub)}
        numbered={numberedFor(key, sub)}
        onChange={(next, picked) =>
          paired ? setProduct(key, vendorKey, next, picked) : setFields({ [key]: next })
        }
        pair={
          paired
            ? {
                name: vendorKey,
                path: joinPath(path, vendorKey),
                uid: joinPath(uid, vendorKey),
                schema: properties[vendorKey],
                state: stateOf(vendorKey),
                required: requiredBy(vendorKey, properties[vendorKey]),
                onChange: (next) => setFields({ [vendorKey]: next }),
              }
            : undefined
        }
      />,
    );
  }

  anyOfMarks(schema).forEach((mark, i) => {
    if (mark.when !== undefined && !holds(mark.when, inner)) return;
    const shown = mark.keys.filter((key) => key in properties && isActive(inner, key));
    if (shown.length === 0) return;
    const missing = shown.every((key) => isEmptyValue(lookup(inner, key)));
    rendered.push(
      <p
        key={`any-of-${i}`}
        className={`wb-field-help wb-any-of${missing ? " wb-any-of-missing" : ""}`}
        data-testid={`any-of-${path === "" ? "(arguments)" : path}`}
        data-missing={missing ? "true" : "false"}
        data-keys={shown.join(" ")}
      >
        At least one of {shown.join(", ")}: {mark.text}
      </p>,
    );
  });

  return <>{rendered}</>;
}
