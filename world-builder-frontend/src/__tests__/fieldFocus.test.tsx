/* The form field a diagnostic names (spec 97 §Editor UI: in Edit, selecting a
 * diagnostic "also opens the form field the diagnostic names when the
 * location is known"). lib/fieldFocus.ts is the shared mechanism: a context
 * and hook for a pane that reads it, and a scope that marks the field's
 * element by its `data-path`.
 */

import { act, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { FieldFocusScope } from "../components/FieldFocusScope";
import {
  diagnosticFieldPath,
  bestFieldPath,
  fieldPathMatches,
  FieldFocusProvider,
  markFocusedField,
  useFieldFocus,
  type FieldFocus,
} from "../lib/fieldFocus";

const POP = "world.pops[pop_main]";
const FIELDS = [
  `${POP}.pop_label`,
  `${POP}.own_funds.opening_amount`,
  `${POP}.product_links[vendor_alpha/prod_gift_alpha].known`,
  `${POP}.product_links[vendor_alpha/prod_gift_alpha].onboarded_count`,
];

function focusOn(path: string | null, nonce = 1, nodeId = "pop:pop_main"): FieldFocus {
  return { nodeId, path, code: "E_LINK_TARGET_MISSING", nonce };
}

describe("field paths", () => {
  it("match the same path, a field inside the named section, or the field that holds it", () => {
    expect(fieldPathMatches(`${POP}.pop_label`, `${POP}.pop_label`)).toBe(true);
    expect(fieldPathMatches(FIELDS[2], `${POP}.product_links`)).toBe(true);
    expect(fieldPathMatches(`${POP}.own_funds`, `${POP}.own_funds.custodian_product`)).toBe(true);
    // A longer name that only starts the same is another field.
    expect(fieldPathMatches(`${POP}.pop_label_long`, `${POP}.pop_label`)).toBe(false);
    expect(fieldPathMatches("world.pops[pop_main_2].pop_label", POP)).toBe(false);
    expect(fieldPathMatches("", POP)).toBe(false);
  });

  it("the best field is the same path, else the first inside, else the innermost holder", () => {
    expect(bestFieldPath(FIELDS, `${POP}.pop_label`)).toBe(`${POP}.pop_label`);
    expect(bestFieldPath(FIELDS, `${POP}.product_links`)).toBe(FIELDS[2]);
    expect(bestFieldPath([POP, `${POP}.own_funds`], `${POP}.own_funds.custodian_product`)).toBe(
      `${POP}.own_funds`,
    );
    expect(bestFieldPath(FIELDS, "world.vendor_agents[vendor_alpha].region_id")).toBeNull();
    expect(bestFieldPath(FIELDS, null)).toBeNull();
  });
});

/** A pane as another component may write one: fields that carry their
 *  document path, and the hook for what a diagnostic names. */
function Pane({ nodeId, paths }: { nodeId: string; paths: string[] }) {
  const focus = useFieldFocus(nodeId);
  return (
    <div data-testid="pane" data-hook-path={focus?.path ?? ""}>
      {paths.map((path) => (
        <label key={path} data-testid="field" data-path={path}>
          <input aria-label={path} defaultValue="" />
        </label>
      ))}
    </div>
  );
}

function Harness({ initial, paths = FIELDS }: { initial: FieldFocus | null; paths?: string[] }) {
  const [focus, setFocus] = useState<FieldFocus | null>(initial);
  const [shown, setShown] = useState(paths);
  // The test drives the focus and the fields through the window.
  Object.assign(window, { __setFocus: setFocus, __setShown: setShown });
  return (
    <FieldFocusProvider value={focus}>
      <FieldFocusScope testId="scope" className="wb-slot" focus={focus}>
        <Pane nodeId="pop:pop_main" paths={shown} />
      </FieldFocusScope>
    </FieldFocusProvider>
  );
}

const drive = window as unknown as {
  __setFocus: (f: FieldFocus | null) => void;
  __setShown: (p: string[]) => void;
};

function focusedFields(): string[] {
  return screen
    .getAllByTestId("field")
    .filter((f) => f.getAttribute("data-field-focused") === "true")
    .map((f) => f.getAttribute("data-path") ?? "");
}

describe("FieldFocusScope", () => {
  it("publishes the focus, marks the field the path names and moves the keyboard focus to it", () => {
    render(<Harness initial={focusOn(`${POP}.own_funds.opening_amount`)} />);
    const scope = screen.getByTestId("scope");
    expect(scope).toHaveAttribute("data-focus-node-id", "pop:pop_main");
    expect(scope).toHaveAttribute("data-focus-path", `${POP}.own_funds.opening_amount`);
    expect(scope).toHaveAttribute("data-focus-code", "E_LINK_TARGET_MISSING");
    expect(scope).toHaveClass("wb-slot");
    expect(focusedFields()).toEqual([`${POP}.own_funds.opening_amount`]);
    expect(screen.getByLabelText(`${POP}.own_funds.opening_amount`)).toHaveFocus();
    // The pane can read the same through the hook.
    expect(screen.getByTestId("pane")).toHaveAttribute(
      "data-hook-path",
      `${POP}.own_funds.opening_amount`,
    );
  });

  it("opens the first field of the section a diagnostic names", () => {
    render(<Harness initial={focusOn(`${POP}.product_links`)} />);
    expect(focusedFields()).toEqual([FIELDS[2]]);
    expect(screen.getByLabelText(FIELDS[2])).toHaveFocus();
  });

  it("marks nothing without a focus, and unmarks when the focus goes", () => {
    render(<Harness initial={null} />);
    expect(screen.getByTestId("scope")).toHaveAttribute("data-focus-path", "");
    expect(focusedFields()).toEqual([]);
    act(() => drive.__setFocus(focusOn(`${POP}.pop_label`)));
    expect(focusedFields()).toEqual([`${POP}.pop_label`]);
    act(() => drive.__setFocus(null));
    expect(focusedFields()).toEqual([]);
    expect(screen.getByTestId("pane")).toHaveAttribute("data-hook-path", "");
  });

  it("finds a field the pane renders later, and takes the keyboard focus once", async () => {
    render(<Harness initial={focusOn(`${POP}.pop_label`)} paths={[]} />);
    expect(screen.queryAllByTestId("field")).toHaveLength(0);
    // The pane fetched its fields.
    act(() => drive.__setShown(FIELDS));
    await waitFor(() => expect(focusedFields()).toEqual([`${POP}.pop_label`]));
    expect(screen.getByLabelText(`${POP}.pop_label`)).toHaveFocus();

    // The author moves on; a later render of the pane does not pull the focus back.
    screen.getByLabelText(FIELDS[1]).focus();
    act(() => drive.__setShown([...FIELDS, `${POP}.daily_active`]));
    await waitFor(() => expect(screen.getAllByTestId("field")).toHaveLength(5));
    expect(focusedFields()).toEqual([`${POP}.pop_label`]);
    expect(screen.getByLabelText(FIELDS[1])).toHaveFocus();

    // Selecting the diagnostic again opens the field again.
    act(() => drive.__setFocus(focusOn(`${POP}.pop_label`, 2)));
    expect(screen.getByLabelText(`${POP}.pop_label`)).toHaveFocus();
  });

  it("the hook answers only for the node the diagnostic is about", () => {
    render(<Harness initial={focusOn(`${POP}.pop_label`, 1, "vendor:vendor_alpha")} />);
    expect(screen.getByTestId("pane")).toHaveAttribute("data-hook-path", "");
  });
});

describe("markFocusedField", () => {
  it("marks one element and clears every other", () => {
    const { container } = render(
      <div>
        <div data-path={`${POP}.pop_label`} data-field-focused="true" />
        <div data-path={`${POP}.pop_count`} />
      </div>,
    );
    const marked = markFocusedField(container, focusOn(`${POP}.pop_count`));
    expect(marked?.getAttribute("data-path")).toBe(`${POP}.pop_count`);
    expect(container.querySelectorAll('[data-field-focused="true"]')).toHaveLength(1);
    expect(markFocusedField(container, focusOn("regions[region_home].calendar_id"))).toBeNull();
    expect(container.querySelectorAll("[data-field-focused]")).toHaveLength(0);
  });
});

// Review finding diagnostic-field-not-opened-for-schema-errors: the field a
// diagnostic names is its `field_path`, written as a pane writes `data-path`.
describe("diagnosticFieldPath", () => {
  it("is the field_path when the diagnostic carries one, else the path", () => {
    expect(
      diagnosticFieldPath({ path: "world.pops.0.pop_count", field_path: `${POP}.pop_count` }),
    ).toBe(`${POP}.pop_count`);
    expect(diagnosticFieldPath({ path: `${POP}.pop_label` })).toBe(`${POP}.pop_label`);
    expect(diagnosticFieldPath({ path: `${POP}.pop_label`, field_path: null })).toBe(
      `${POP}.pop_label`,
    );
    expect(diagnosticFieldPath({ path: null })).toBeNull();
  });
});
