/* Test harness for the generated forms (spec 97 §Editor UI): the catalog of
 * the running service (fixtures/kitCatalog.json, written by
 * scripts/capture-fixtures.mjs: operations, kits, helpers with `references`),
 * and helpers that drive a form the way an author does: through its labeled
 * controls and its pickers.
 */

import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";
import { vi } from "vitest";

import { OperationForm, type OperationFormProps } from "../components/OperationForm";
import type {
  ArgumentSchema,
  Catalog,
  CatalogEntry,
  OperationCall,
  ReferenceIndex,
} from "../lib/editorTypes";
import kitCatalog from "./fixtures/kitCatalog.json";

const captured = kitCatalog as unknown as {
  _template: string;
  kits: CatalogEntry[];
  operations: CatalogEntry[];
  groups: string[];
  helpers: Catalog["helpers"];
};

function copy<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

/** The catalog as `GET /session/{id}/operations` answered it. A fresh copy. */
export function capturedCatalog(): Catalog {
  return {
    ok: true,
    session_id: "sess_fixture",
    operations: copy(captured.operations),
    kits: copy(captured.kits),
    groups: copy(captured.groups),
    helpers: copy(captured.helpers),
  };
}

/** The captured catalog for a draft that holds nothing: every reference
 *  kind is there and empty, so each picker is a text field. For page flows
 *  that are not about the pickers. */
export function capturedCatalogOfEmptyDraft(): Catalog {
  const catalog = capturedCatalog();
  const references: ReferenceIndex = {};
  for (const kind of Object.keys(catalog.helpers.references ?? {})) references[kind] = [];
  return { ...catalog, helpers: { ...catalog.helpers, references } };
}

/** `helpers.references` of the captured catalog. */
export function capturedReferences(): ReferenceIndex {
  return copy(captured.helpers.references ?? {});
}

/** Every operation and kit of the captured catalog. */
export function allEntries(): CatalogEntry[] {
  return copy([...captured.operations, ...captured.kits]);
}

export function entryOf(name: string): CatalogEntry {
  const entry = [...captured.operations, ...captured.kits].find((e) => e.name === name);
  if (!entry) throw new Error(`the captured catalog has no '${name}'`);
  return copy(entry);
}

/** A catalog entry made for one test: the arguments and nothing else. */
export function entryWith(
  properties: Record<string, ArgumentSchema>,
  more: Partial<CatalogEntry["arguments"]> = {},
  name = "probe",
): CatalogEntry {
  return {
    name,
    group: "document",
    summary: "A probe operation.",
    kit: false,
    arguments: { type: "object", properties, required: [], additionalProperties: false, ...more },
    required_companions: [],
    validation_codes: [],
  };
}

export interface RenderedForm {
  onSubmit: ReturnType<typeof vi.fn>;
  user: UserEvent;
  /** Click Preview and return what the form handed over, or null. */
  submit: () => Promise<OperationCall | null>;
  rerender: (props: Partial<OperationFormProps>) => void;
}

/** Render the form of an entry with the captured references and unused ids. */
export function renderForm(
  entry: CatalogEntry | string,
  props: Partial<OperationFormProps> = {},
): RenderedForm {
  const resolved = typeof entry === "string" ? entryOf(entry) : entry;
  const onSubmit = vi.fn();
  const user = userEvent.setup();
  const base: OperationFormProps = {
    entry: resolved,
    references: capturedReferences(),
    suggestedIds: copy(captured.helpers.suggested_ids),
    onSubmit,
    ...props,
  };
  const view = render(<OperationForm {...base} />);
  return {
    onSubmit,
    user,
    submit: async () => {
      const before = onSubmit.mock.calls.length;
      await user.click(screen.getByTestId("operation-form-submit"));
      return onSubmit.mock.calls.length > before
        ? (onSubmit.mock.calls[onSubmit.mock.calls.length - 1][0] as OperationCall)
        : null;
    },
    rerender: (next) => view.rerender(<OperationForm {...base} {...next} />),
  };
}

/** The control labeled with the dotted path of an argument. */
export function control(path: string): HTMLElement {
  const found = screen.getByLabelText(path);
  if (found.getAttribute("data-arg-path") !== path && !path.includes(" ")) {
    throw new Error(`the control labeled '${path}' carries data-arg-path '${found.getAttribute("data-arg-path")}'`);
  }
  return found;
}

/** Open the picker of an argument and choose the entry with this id from its
 *  list. Fails when the picker does not offer it. */
export async function pick(user: UserEvent, path: string, id: string): Promise<void> {
  const input = control(path);
  if (input.getAttribute("role") !== "combobox") {
    throw new Error(`'${path}' is not a picker (role ${input.getAttribute("role")})`);
  }
  await user.click(input);
  const list = screen.getByRole("listbox", { name: `Entries for ${path}` });
  const option = within(list)
    .getAllByRole("option")
    .find((el) => el.getAttribute("data-value") === id);
  if (!option) {
    const offered = within(list).getAllByRole("option").map((el) => el.getAttribute("data-value"));
    throw new Error(`the picker of '${path}' does not offer '${id}'; it offers ${offered.join(", ")}`);
  }
  await user.click(option);
}

/** The ids the picker of an argument offers, in order. */
export async function offeredBy(user: UserEvent, path: string): Promise<string[]> {
  const input = control(path);
  await user.click(input);
  const list = screen.queryByRole("listbox", { name: `Entries for ${path}` });
  const ids = list
    ? within(list).getAllByRole("option").map((el) => el.getAttribute("data-value") ?? "")
    : [];
  await user.keyboard("{Escape}");
  return ids;
}

/** Every raw JSON input the form shows, at any depth. */
export function jsonInputs(): HTMLTextAreaElement[] {
  return Array.from(document.querySelectorAll<HTMLTextAreaElement>("form textarea"));
}

/** Open what the form keeps folded, until nothing is left to open: every
 *  optional group added, and a row added to every list and a key to every map
 *  that has none. Uses plain events: this is about what is rendered, not how.
 *  Calling it again adds nothing to what is already open. */
export function openEverything(): void {
  for (let round = 0; round < 2000; round += 1) {
    const button = Array.from(
      document.querySelectorAll<HTMLButtonElement>(
        '[data-testid^="group-add-"], [data-testid^="rows-add-"], [data-testid^="map-add-"]',
      ),
    ).find((candidate) => {
      const id = candidate.getAttribute("data-testid") ?? "";
      if (id.startsWith("group-add-")) return true;
      const holder = candidate.closest('[data-kind="rows"], [data-kind="map"]');
      return holder?.getAttribute("data-count") === "0";
    });
    if (!button) return;
    // One at a time: a click re-renders the form.
    fireEvent.click(button);
  }
  throw new Error("the form kept offering groups to open");
}
