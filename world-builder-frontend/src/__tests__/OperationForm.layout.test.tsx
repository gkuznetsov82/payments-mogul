/* A long operation form keeps what the author needs in view (spec 97
 * §Editor UI: "When a kit asks the author to choose among candidates, the
 * form offers those candidates"; "Required fields and required money facts
 * are marked before the author submits").
 *
 * The form has one scrolling region, with the fields in it. Its actions and
 * what a refused preview said are outside that region: a field that takes
 * the focus is never behind the actions, and the refusal stays in view while
 * the form is on the field it names. A test DOM has no layout, so these tests
 * hold the structure that makes it so, the scroll the form asks for, and the
 * style rules the structure depends on.
 */

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Modal } from "../components/Modal";
import { OperationForm } from "../components/OperationForm";
import type { Refusal } from "../lib/editorTypes";
import { capturedReferences, control, entryOf, entryWith, renderForm } from "./formHarness";

afterEach(() => {
  vi.restoreAllMocks();
  delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
});

/** The rule of a selector in a stylesheet, as text. */
function rule(css: string, selector: string): string {
  const at = css.indexOf(`\n${selector} {`);
  if (at < 0) throw new Error(`no rule for '${selector}'`);
  return css.slice(at, css.indexOf("}", at));
}

const styles = readFileSync(resolve(__dirname, "..", "styles.css"), "utf8");

describe("the form's scrolling region", () => {
  it("holds the header and the fields; the actions are under it, not in it", () => {
    renderForm("kit_four_party_card_path");
    const form = screen.getByTestId("operation-form");
    const region = screen.getByTestId("operation-form-scroll");
    const actions = form.querySelector(".wb-opform-actions")!;
    expect(region.parentElement).toBe(form);
    expect(actions.parentElement).toBe(form);
    expect(region.contains(actions)).toBe(false);
    // The actions come after the region, in the form.
    expect(region.compareDocumentPosition(actions) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    for (const id of ["operation-form-submit", "operation-form-name", "operation-summary"]) {
      expect(region.contains(screen.getByTestId(id))).toBe(id !== "operation-form-submit");
    }
    // Every control of the form is in the region: none can be behind the actions.
    const controls = form.querySelectorAll("[data-arg-path]");
    expect(controls.length).toBeGreaterThan(40);
    for (const el of controls) expect(region.contains(el)).toBe(true);
    // The required money fact of the scheme is one of them.
    expect(region.contains(control("scheme.settlement_opening_amount"))).toBe(true);
  });

  it("is the element that scrolls: the actions do not float over the fields", () => {
    const scroll = rule(styles, ".wb-opform-scroll");
    expect(scroll).toMatch(/overflow:\s*auto/);
    expect(scroll).toMatch(/min-height:\s*0/);
    // Positioned descendants (a picker's list, the hidden part of a label)
    // scroll with it and do not make the backdrop scroll.
    expect(scroll).toMatch(/position:\s*relative/);
    const actions = rule(styles, ".wb-opform-actions");
    expect(actions).not.toMatch(/position:\s*sticky/);
    expect(actions).toMatch(/flex:\s*0 0 auto/);
    expect(rule(styles, ".wb-opform")).toMatch(/flex-direction:\s*column/);
    // In the dialog the body does not scroll around the form.
    const fill = rule(styles, ".wb-modal-body-fill");
    expect(fill).toMatch(/overflow:\s*hidden/);
    expect(fill).toMatch(/min-height:\s*0/);
    // Any other dialog keeps a footer over its scrolling body: what is
    // scrolled into view stops above it.
    expect(rule(styles, ".wb-modal-body")).toMatch(/scroll-padding-bottom:\s*\d+px/);
  });

  it("a dialog made to hold the form hands its body over to the form's own region", () => {
    render(
      <Modal title="Operation" testId="dialog" fill>
        <OperationForm entry={entryOf("kit_channel")} references={capturedReferences()} onSubmit={() => {}} />
      </Modal>,
    );
    const body = screen.getByTestId("dialog").querySelector(".wb-modal-body")!;
    expect(body).toHaveClass("wb-modal-body-fill");
    expect(screen.getByTestId("operation-form").parentElement).toBe(body);
  });
});

describe("a refused preview on a long form", () => {
  const refusal: Refusal = {
    reason: "missing_argument",
    message: "kit_channel: outgoing_intent_ids.Spend is read under 2 ids; give the argument.",
    operation: "kit_channel",
    index: 0,
    from_kit: null,
    details: {
      missing: ["outgoing_intent_ids.Spend"],
      candidates: { "outgoing_intent_ids.Spend": ["Purchase-Clearing-Issuer", "Lark-Buy"] },
    },
  };

  it("keeps what was refused out of the scrolling region, above it", () => {
    renderForm("kit_channel", { refusal });
    const form = screen.getByTestId("operation-form");
    const region = screen.getByTestId("operation-form-scroll");
    const shown = screen.getByTestId("operation-form-refusal");
    expect(shown.parentElement).toBe(form);
    expect(region.contains(shown)).toBe(false);
    expect(shown.compareDocumentPosition(region) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(shown).toHaveTextContent("outgoing_intent_ids.Spend is read under 2 ids");
  });

  it("brings the whole asked field to the middle of the region: its input and its candidates", async () => {
    const scrolled: { el: Element; arg: unknown }[] = [];
    (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView = function (this: Element, arg: unknown) {
      scrolled.push({ el: this, arg });
    };
    // The ids of a single-message channel are Spend and Return.
    renderForm("kit_channel", { refusal, initialValues: { message_pattern: "single_message" } });
    const input = await waitFor(() => control("outgoing_intent_ids.Spend"));
    await waitFor(() => expect(input).toHaveFocus());
    expect(scrolled).toHaveLength(1);
    // The block that is scrolled is the field: label, input, message, candidates.
    const block = scrolled[0].el as HTMLElement;
    expect(block).toBe(screen.getByTestId("field-outgoing_intent_ids.Spend"));
    expect(scrolled[0].arg).toEqual({ block: "center" });
    expect(block.contains(input)).toBe(true);
    const candidates = within(block).getByRole("group", { name: "Candidates for outgoing_intent_ids.Spend" });
    expect(within(candidates).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "Purchase-Clearing-Issuer",
      "Lark-Buy",
    ]);
    expect(screen.getByTestId("operation-form-scroll").contains(block)).toBe(true);
  });
});

describe("a submit that a field stops", () => {
  it("puts the focus on the first such field and names how many there are beside the actions", async () => {
    const scrolled: Element[] = [];
    (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView = function (this: Element) {
      scrolled.push(this);
    };
    const entry = entryWith(
      { note: { type: "string" }, vendor_id: { type: "string" }, count: { type: "integer" } },
      { required: ["vendor_id", "count"] },
    );
    const { user, submit } = renderForm(entry);
    await user.click(control("note"));
    expect(await submit()).toBeNull();
    await waitFor(() => expect(control("vendor_id")).toHaveFocus());
    expect(scrolled).toEqual([screen.getByTestId("field-vendor_id")]);
    // The count is outside the scrolling region, with the actions.
    const errors = screen.getByTestId("operation-form-errors");
    expect(errors).toHaveTextContent("2 fields must be corrected");
    expect(screen.getByTestId("operation-form-scroll").contains(errors)).toBe(false);
    // The next stop is the next field, once the first is given.
    await user.type(control("vendor_id"), "v");
    expect(await submit()).toBeNull();
    await waitFor(() => expect(control("count")).toHaveFocus());
  });
});
