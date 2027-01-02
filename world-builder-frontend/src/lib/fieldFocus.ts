// The form field a diagnostic names (spec 97 §Editor UI: "Open party shows
// the party in World, and in Edit it also opens the form field the
// diagnostic names when the location is known").
//
// A diagnostic of the service may carry `node_id` (the analysis node it is
// about), `field_path` (the path of the form field, as the pane writes it)
// and `path` (the loader's location). In Edit, Open party on such a
// diagnostic (Checks, chapter 104) selects that node, so World shows its
// form, and publishes the field path here as the field to open
// (`diagnosticFieldPath`). A diagnostic that names a config section and no
// party opens that section the same way: the page names a section as the
// node `section:<id>` (views/sectionFields.ts).
//
// HOW A PANE READS IT. Two ways, both fed by App.tsx:
//
// 1. The hook. `useFieldFocus(nodeId)` returns `{nodeId, path, code, nonce}`
//    while a diagnostic of that node is the one selected, else null. A pane
//    that renders fields may compare `path` with its own field paths
//    (`fieldPathMatches`, `bestFieldPath`) and open, expand or scroll to the
//    match. `nonce` changes on every selection, so selecting the same
//    diagnostic twice can act twice.
// 2. The DOM. `FieldFocusScope` (components/FieldFocusScope.tsx) wraps the
//    pane. It carries `data-focus-node-id`, `data-focus-path` and
//    `data-focus-code`, and marks the element under it whose `data-path`
//    names the field with `data-field-focused="true"`, scrolls it into view
//    and moves the keyboard focus to its first input. A pane only has to put
//    the document path of a field on that field's element as `data-path`.
//
// Nothing here knows the config schema: paths are compared as text.

import { createContext, useContext } from "react";

export interface FieldFocus {
  /** The analysis node whose pane shows the field. */
  nodeId: string;
  /** The document path the diagnostic names, when it names one. */
  path: string | null;
  /** The diagnostic's code. */
  code: string | null;
  /** Changes on every selection of a diagnostic. */
  nonce: number;
}

export const FieldFocusContext = createContext<FieldFocus | null>(null);

/** Provider of the field to open; App.tsx sets it in Edit mode. */
export const FieldFocusProvider = FieldFocusContext.Provider;

/** The field a selected diagnostic names. With `nodeId`, only while the
 *  diagnostic is about that node. */
export function useFieldFocus(nodeId?: string | null): FieldFocus | null {
  const focus = useContext(FieldFocusContext);
  if (!focus) return null;
  if (nodeId !== undefined && focus.nodeId !== nodeId) return null;
  return focus;
}

/** True when `prefix` is `path` or a parent of it (`a.b` of `a.b[c].d`). */
function isPathPrefix(prefix: string, path: string): boolean {
  if (!path.startsWith(prefix)) return false;
  if (path.length === prefix.length) return true;
  const next = path[prefix.length];
  return next === "." || next === "[";
}

/** Whether a field at `fieldPath` is the location `focusPath` names: the same
 *  path, a field inside the named section, or the field that holds the named
 *  location. */
export function fieldPathMatches(fieldPath: string, focusPath: string): boolean {
  if (!fieldPath || !focusPath) return false;
  return isPathPrefix(focusPath, fieldPath) || isPathPrefix(fieldPath, focusPath);
}

/**
 * The one of `fieldPaths` that best answers `focusPath`: the same path; else
 * the first field inside the named section; else the innermost field that
 * holds the named location. Null when none does.
 */
export function bestFieldPath(fieldPaths: string[], focusPath: string | null): string | null {
  if (!focusPath) return null;
  if (fieldPaths.includes(focusPath)) return focusPath;
  const inside = fieldPaths.find((p) => p !== "" && isPathPrefix(focusPath, p));
  if (inside !== undefined) return inside;
  let holder: string | null = null;
  for (const p of fieldPaths) {
    if (p === "" || !isPathPrefix(p, focusPath)) continue;
    if (holder === null || p.length > holder.length) holder = p;
  }
  return holder;
}

/**
 * The path of the form field a diagnostic names. The service gives it as
 * `field_path`, written the way a pane writes the `data-path` of that field
 * (entities by id), so the two compare equal. A diagnostic without one names
 * its field by `path`, the loader's own location.
 */
export function diagnosticFieldPath(diag: {
  path?: string | null;
  field_path?: string | null;
}): string | null {
  return diag.field_path || diag.path || null;
}

/** The attribute a pane puts on a field's element: its document path. */
export const FIELD_PATH_ATTR = "data-path";

/** The attribute `markFocusedField` sets on the field a diagnostic names. */
export const FIELD_FOCUSED_ATTR = "data-field-focused";

/**
 * Mark, under `container`, the element whose `data-path` best answers the
 * focus, and unmark every other. Returns the marked element, or null when the
 * focus is empty or no element answers it.
 */
export function markFocusedField(
  container: ParentNode,
  focus: FieldFocus | null,
): HTMLElement | null {
  const elements = Array.from(container.querySelectorAll<HTMLElement>(`[${FIELD_PATH_ATTR}]`));
  const best = focus
    ? bestFieldPath(
        elements.map((el) => el.getAttribute(FIELD_PATH_ATTR) ?? ""),
        focus.path,
      )
    : null;
  let marked: HTMLElement | null = null;
  for (const el of elements) {
    const isIt = best !== null && marked === null && el.getAttribute(FIELD_PATH_ATTR) === best;
    if (isIt) {
      marked = el;
      if (el.getAttribute(FIELD_FOCUSED_ATTR) !== "true") el.setAttribute(FIELD_FOCUSED_ATTR, "true");
    } else if (el.hasAttribute(FIELD_FOCUSED_ATTR)) {
      el.removeAttribute(FIELD_FOCUSED_ATTR);
    }
  }
  return marked;
}
