// A form for one operation of the catalog (spec 97 §Editor UI: "Saving the
// form previews one operation or a small batch").
//
// The form is generated from the catalog entry alone: one labeled input per
// argument of the entry's JSON Schema. It holds no schema of its own, so an
// operation the service adds is reachable without a UI change.
//
// PROPS
//   entry          the catalog entry (`GET /session/{id}/operations`)
//   initialValues  argument values to start from (ids prefilled by a graph
//                  action, a details-pane field, a kit default, ...)
//   knownValues    argument name -> values already in the draft; offered as
//                  suggestions on a text input, never enforced
//   suggestedIds   argument name -> one unused id (`catalog.helpers.suggested_ids`);
//                  offered as a button, applied only when the user takes it
//   busy           disables Submit while a preview is running
//   submitLabel    text of the submit button (default "Preview")
//   onSubmit       called with `{op, args}`; `args` holds only the arguments
//                  the user set (an empty input is "not given")
//   onAddToBatch   optional; renders "Add to batch" beside the submit button.
//                  Called with the same `{op, args}` instead of `onSubmit`:
//                  the operation is queued to be previewed with others as
//                  one batch (components/BatchTray.tsx)
//   onCancel       optional; renders a Cancel button
//
// Input per schema: string -> text; number / integer -> number; boolean ->
// not set / true / false; enum -> select; the money `anyOf` (a number or
// `{amount, currency}`) -> amount + optional currency; object, array and
// anything else -> a JSON textarea whose parse error is shown.
//
// The only checks made here are that a required argument is given and that
// what was typed can be read as the declared type. Everything else is the
// service's: a refused operation comes back as a refusal, a world rule as a
// validation code of the preview.

import { useId, useMemo, useState, type FormEvent } from "react";

import type { ArgumentSchema, CatalogEntry, OperationCall } from "../lib/editorTypes";

export type ArgumentKind =
  | "string"
  | "number"
  | "integer"
  | "boolean"
  | "enum"
  | "money"
  | "json";

function schemaTypes(schema: ArgumentSchema): string[] {
  const declared = schema.type;
  const list = Array.isArray(declared) ? declared : declared ? [declared] : [];
  return list.filter((t) => t !== "null");
}

/** The money schema of the registry: a number, or `{amount, currency}`. */
export function isMoneySchema(schema: ArgumentSchema): boolean {
  if (!Array.isArray(schema.anyOf) || schema.anyOf.length !== 2) return false;
  const hasNumber = schema.anyOf.some((o) => schemaTypes(o).join() === "number");
  const hasObject = schema.anyOf.some(
    (o) =>
      schemaTypes(o).join() === "object" &&
      Boolean(o.properties && "amount" in o.properties && "currency" in o.properties),
  );
  return hasNumber && hasObject;
}

export function argumentKind(schema: ArgumentSchema): ArgumentKind {
  if (isMoneySchema(schema)) return "money";
  if (schema.anyOf) return "json";
  const types = schemaTypes(schema);
  if (Array.isArray(schema.enum) && schema.enum.length > 0 && types.length <= 1) {
    const t = types[0];
    if (t === undefined || t === "string" || t === "number" || t === "integer") return "enum";
  }
  if (types.length !== 1) return "json";
  switch (types[0]) {
    case "string":
      return "string";
    case "number":
      return "number";
    case "integer":
      return "integer";
    case "boolean":
      return "boolean";
    default:
      return "json";
  }
}

const CURRENCY_SUFFIX = "::currency";

function initialText(
  schema: ArgumentSchema,
  value: unknown,
): { text: string; currency: string } {
  if (value === undefined || value === null) return { text: "", currency: "" };
  switch (argumentKind(schema)) {
    case "money":
      if (typeof value === "object") {
        const money = value as { amount?: unknown; currency?: unknown };
        return {
          text: money.amount === undefined || money.amount === null ? "" : String(money.amount),
          currency: typeof money.currency === "string" ? money.currency : "",
        };
      }
      return { text: String(value), currency: "" };
    case "enum": {
      const idx = (schema.enum ?? []).findIndex((option) => option === value);
      return { text: idx >= 0 ? String(idx) : "", currency: "" };
    }
    case "json":
      return { text: JSON.stringify(value, null, 2), currency: "" };
    default:
      return { text: String(value), currency: "" };
  }
}

function initialState(
  entry: CatalogEntry,
  initialValues: Record<string, unknown> | undefined,
): Record<string, string> {
  const state: Record<string, string> = {};
  for (const [name, schema] of Object.entries(entry.arguments.properties)) {
    const { text, currency } = initialText(schema, initialValues?.[name]);
    state[name] = text;
    if (argumentKind(schema) === "money") state[name + CURRENCY_SUFFIX] = currency;
  }
  return state;
}

type ReadResult =
  | { given: false; error?: string }
  | { given: true; value: unknown }
  | { given: true; error: string };

function readArgument(schema: ArgumentSchema, text: string, currency: string): ReadResult {
  const kind = argumentKind(schema);
  const raw = text.trim();
  if (kind === "money") {
    const cur = currency.trim();
    if (raw === "") {
      if (cur !== "") return { given: true, error: "give an amount with the currency" };
      return { given: false };
    }
    const amount = Number(raw);
    if (!Number.isFinite(amount)) return { given: true, error: "not a number" };
    return { given: true, value: cur === "" ? amount : { amount, currency: cur } };
  }
  if (raw === "") return { given: false };
  switch (kind) {
    case "string":
      return { given: true, value: raw };
    case "number":
    case "integer": {
      const n = Number(raw);
      if (!Number.isFinite(n)) return { given: true, error: "not a number" };
      if (kind === "integer" && !Number.isInteger(n)) {
        return { given: true, error: "not a whole number" };
      }
      return { given: true, value: n };
    }
    case "boolean":
      return { given: true, value: raw === "true" };
    case "enum": {
      const options = schema.enum ?? [];
      const idx = Number(raw);
      if (!Number.isInteger(idx) || idx < 0 || idx >= options.length) {
        return { given: true, error: "not one of the listed values" };
      }
      return { given: true, value: options[idx] };
    }
    default:
      try {
        return { given: true, value: JSON.parse(raw) };
      } catch (exc) {
        return {
          given: true,
          error: `not valid JSON: ${exc instanceof Error ? exc.message : String(exc)}`,
        };
      }
  }
}

/** A JSON value with the shape a schema declares: the required keys of an
 *  object with empty values, one item for an array. A starting point to type
 *  into, never a default the form submits on its own. */
export function skeletonFor(schema: ArgumentSchema, depth = 0): unknown {
  if (depth > 4) return null;
  if (isMoneySchema(schema)) return 0;
  if (Array.isArray(schema.enum) && schema.enum.length > 0) return schema.enum[0];
  const types = schemaTypes(schema);
  switch (types[0]) {
    case "object": {
      const out: Record<string, unknown> = {};
      const props = schema.properties ?? {};
      const required = schema.required ?? [];
      const keys = required.length > 0 ? required.filter((k) => k in props) : Object.keys(props);
      for (const key of keys) out[key] = skeletonFor(props[key], depth + 1);
      return out;
    }
    case "array":
      return schema.items ? [skeletonFor(schema.items, depth + 1)] : [];
    case "string":
      return "";
    case "number":
    case "integer":
      return 0;
    case "boolean":
      return false;
    default:
      return null;
  }
}

/** The keys a JSON argument may hold, when its schema declares them. */
function declaredKeys(
  schema: ArgumentSchema,
): { properties: Record<string, ArgumentSchema>; required: string[]; each: boolean } | null {
  if (schema.properties && Object.keys(schema.properties).length > 0) {
    return { properties: schema.properties, required: schema.required ?? [], each: false };
  }
  const items = schema.items;
  if (items?.properties && Object.keys(items.properties).length > 0) {
    return { properties: items.properties, required: items.required ?? [], each: true };
  }
  return null;
}

function typeHint(schema: ArgumentSchema, kind: ArgumentKind): string {
  if (kind === "money") return "money";
  if (kind === "enum") return "choice";
  if (kind === "json") {
    const types = schemaTypes(schema);
    if (types.length === 1) return `${types[0]} (JSON)`;
    return "JSON";
  }
  return kind;
}

export interface OperationFormProps {
  entry: CatalogEntry;
  initialValues?: Record<string, unknown>;
  knownValues?: Record<string, string[]>;
  suggestedIds?: Record<string, string>;
  busy?: boolean;
  submitLabel?: string;
  onSubmit: (call: OperationCall) => void;
  onAddToBatch?: (call: OperationCall) => void;
  onCancel?: () => void;
}

export function OperationForm({
  entry,
  initialValues,
  knownValues,
  suggestedIds,
  busy = false,
  submitLabel = "Preview",
  onSubmit,
  onAddToBatch,
  onCancel,
}: OperationFormProps) {
  const formId = useId();
  const [values, setValues] = useState<Record<string, string>>(() =>
    initialState(entry, initialValues),
  );
  const [errors, setErrors] = useState<Record<string, string>>({});

  const properties = entry.arguments.properties;
  const required = useMemo(() => new Set(entry.arguments.required ?? []), [entry]);
  // Required arguments first, then the declared order.
  const names = useMemo(() => {
    const all = Object.keys(properties);
    return [...all.filter((n) => required.has(n)), ...all.filter((n) => !required.has(n))];
  }, [properties, required]);

  function setValue(key: string, text: string) {
    setValues((prev) => ({ ...prev, [key]: text }));
    const name = key.endsWith(CURRENCY_SUFFIX) ? key.slice(0, -CURRENCY_SUFFIX.length) : key;
    setErrors((prev) => {
      if (!(name in prev)) return prev;
      const next = { ...prev };
      delete next[name];
      return next;
    });
  }

  /** The operation as typed, or null (with the errors shown) when an
   *  argument is missing or cannot be read. */
  function readCall(): OperationCall | null {
    const args: Record<string, unknown> = {};
    const nextErrors: Record<string, string> = {};
    for (const name of names) {
      const schema = properties[name];
      const result = readArgument(
        schema,
        values[name] ?? "",
        values[name + CURRENCY_SUFFIX] ?? "",
      );
      if (result.given && "error" in result) {
        nextErrors[name] = result.error;
      } else if (result.given) {
        args[name] = result.value;
      } else if (required.has(name)) {
        nextErrors[name] = "required";
      }
    }
    setErrors(nextErrors);
    if (Object.keys(nextErrors).length > 0) return null;
    return { op: entry.name, args };
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const call = readCall();
    if (call) onSubmit(call);
  }

  function handleAddToBatch() {
    const call = readCall();
    if (call) onAddToBatch?.(call);
  }

  return (
    <form
      className="wb-opform"
      data-testid="operation-form"
      data-op={entry.name}
      noValidate
      onSubmit={handleSubmit}
    >
      <header className="wb-opform-header">
        <h3>
          <span data-testid="operation-form-name">{entry.name}</span>
          {entry.kit && <span className="wb-kind-tag">kit</span>}
        </h3>
        <p className="wb-opform-summary" data-testid="operation-summary">
          {entry.summary}
        </p>
        {entry.kit && entry.shape && (
          <p className="wb-opform-meta" data-testid="operation-shape">
            Creates: {entry.shape}
          </p>
        )}
        {entry.kit && entry.authors && (
          <p className="wb-opform-meta" data-testid="operation-authors">
            Authors: {entry.authors}
          </p>
        )}
        {entry.required_companions.length > 0 && (
          <div className="wb-opform-meta" data-testid="operation-companions">
            <span className="wb-opform-meta-label">Required companions</span>
            <ul>
              {entry.required_companions.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
          </div>
        )}
        {entry.validation_codes.length > 0 && (
          <details
            className="wb-opform-meta"
            data-testid="operation-codes"
            open={entry.validation_codes.length <= 4}
          >
            <summary className="wb-opform-meta-label">
              Written to satisfy ({entry.validation_codes.length} validation code
              {entry.validation_codes.length === 1 ? "" : "s"})
            </summary>
            <span className="wb-code-list">
              {entry.validation_codes.map((code) => (
                <code key={code} className="wb-code">
                  {code}
                </code>
              ))}
            </span>
          </details>
        )}
      </header>

      {names.length === 0 && (
        <p className="wb-empty" data-testid="operation-no-arguments">
          This operation takes no arguments.
        </p>
      )}

      <div className="wb-opform-fields">
        {names.map((name) => {
          const schema = properties[name];
          const kind = argumentKind(schema);
          const inputId = `${formId}-${name}`;
          const isRequired = required.has(name);
          const error = errors[name];
          const known = knownValues?.[name];
          const suggestion = suggestedIds?.[name];
          const listId = known && known.length > 0 ? `${inputId}-known` : undefined;
          const declared = kind === "json" ? declaredKeys(schema) : null;
          const common = {
            id: inputId,
            "data-testid": `arg-${name}`,
            "aria-invalid": error ? true : undefined,
            "aria-required": isRequired ? true : undefined,
            "aria-describedby": schema.description ? `${inputId}-help` : undefined,
          } as const;
          return (
            <div
              key={name}
              className={`wb-field${error ? " wb-field-invalid" : ""}`}
              data-testid={`field-${name}`}
              data-kind={kind}
              data-required={isRequired ? "true" : "false"}
            >
              <label htmlFor={inputId} className="wb-field-label">
                <span className="wb-field-name">{name}</span>
                {isRequired && (
                  <span className="wb-field-required" title="required">
                    {" "}
                    *
                  </span>
                )}
                <span className="wb-field-type">{typeHint(schema, kind)}</span>
              </label>

              {kind === "string" && (
                <>
                  <input
                    {...common}
                    type="text"
                    list={listId}
                    autoComplete="off"
                    spellCheck={false}
                    value={values[name] ?? ""}
                    onChange={(e) => setValue(name, e.target.value)}
                  />
                  {listId && (
                    <datalist id={listId}>
                      {known!.map((v) => (
                        <option key={v} value={v} />
                      ))}
                    </datalist>
                  )}
                </>
              )}

              {(kind === "number" || kind === "integer") && (
                <input
                  {...common}
                  type="number"
                  step={kind === "integer" ? 1 : "any"}
                  value={values[name] ?? ""}
                  onChange={(e) => setValue(name, e.target.value)}
                />
              )}

              {kind === "boolean" && (
                <select
                  {...common}
                  value={values[name] ?? ""}
                  onChange={(e) => setValue(name, e.target.value)}
                >
                  <option value="">(not set)</option>
                  <option value="true">true</option>
                  <option value="false">false</option>
                </select>
              )}

              {kind === "enum" && (
                <select
                  {...common}
                  value={values[name] ?? ""}
                  onChange={(e) => setValue(name, e.target.value)}
                >
                  <option value="">(not set)</option>
                  {(schema.enum ?? []).map((option, idx) => (
                    <option key={idx} value={String(idx)}>
                      {String(option)}
                    </option>
                  ))}
                </select>
              )}

              {kind === "money" && (
                <span className="wb-field-money">
                  <input
                    {...common}
                    type="number"
                    step="any"
                    placeholder="amount"
                    value={values[name] ?? ""}
                    onChange={(e) => setValue(name, e.target.value)}
                  />
                  <input
                    type="text"
                    data-testid={`arg-${name}-currency`}
                    aria-label={`${name} currency`}
                    placeholder="currency (optional)"
                    maxLength={3}
                    autoComplete="off"
                    spellCheck={false}
                    value={values[name + CURRENCY_SUFFIX] ?? ""}
                    onChange={(e) => setValue(name + CURRENCY_SUFFIX, e.target.value)}
                  />
                </span>
              )}

              {kind === "json" && (
                <>
                  <textarea
                    {...common}
                    rows={4}
                    spellCheck={false}
                    placeholder="JSON"
                    value={values[name] ?? ""}
                    onChange={(e) => setValue(name, e.target.value)}
                  />
                  {declared && (
                    <details className="wb-field-keys" data-testid={`arg-keys-${name}`}>
                      <summary>
                        {declared.each ? "Keys of each item" : "Keys"} (
                        {Object.keys(declared.properties).length})
                      </summary>
                      <ul>
                        {Object.entries(declared.properties).map(([key, sub]) => (
                          <li key={key}>
                            <code>{key}</code>
                            {declared.required.includes(key) && (
                              <span className="wb-field-required"> *</span>
                            )}{" "}
                            <span className="wb-muted">{typeHint(sub, argumentKind(sub))}</span>
                            {sub.description && <> — {sub.description}</>}
                          </li>
                        ))}
                      </ul>
                    </details>
                  )}
                  {declared && (values[name] ?? "").trim() === "" && (
                    <button
                      type="button"
                      className="wb-field-suggest"
                      data-testid={`template-${name}`}
                      title="Fill in the required keys with empty values to type over"
                      onClick={() =>
                        setValue(name, JSON.stringify(skeletonFor(schema), null, 2))
                      }
                    >
                      insert required keys
                    </button>
                  )}
                </>
              )}

              {suggestion && kind === "string" && (values[name] ?? "") === "" && (
                <button
                  type="button"
                  className="wb-field-suggest"
                  data-testid={`suggest-${name}`}
                  title="An id the draft does not use yet. Nothing is applied until you preview."
                  onClick={() => setValue(name, suggestion)}
                >
                  unused id: {suggestion}
                </button>
              )}

              {schema.description && (
                <p id={`${inputId}-help`} className="wb-field-help">
                  {schema.description}
                  {schema.default !== undefined && (
                    <> Default: {JSON.stringify(schema.default)}.</>
                  )}
                </p>
              )}
              {error && (
                <p className="wb-field-error" role="alert" data-testid={`arg-error-${name}`}>
                  {error}
                </p>
              )}
            </div>
          );
        })}
      </div>

      <footer className="wb-opform-actions">
        <button type="submit" data-testid="operation-form-submit" disabled={busy}>
          {busy ? "Previewing…" : submitLabel}
        </button>
        {onAddToBatch && (
          <button
            type="button"
            data-testid="operation-form-add-to-batch"
            title="Queue this operation, to preview it with others as one batch"
            onClick={handleAddToBatch}
          >
            Add to batch
          </button>
        )}
        {onCancel && (
          <button type="button" data-testid="operation-form-cancel" onClick={onCancel}>
            Cancel
          </button>
        )}
        <span className="wb-field-help">
          Nothing changes until you confirm the preview.
        </span>
      </footer>
    </form>
  );
}
