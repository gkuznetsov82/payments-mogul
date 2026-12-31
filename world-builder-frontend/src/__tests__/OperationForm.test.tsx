/* The generated operation form (spec 97 §Editor UI, ADR-0012 decision 26):
 * one control per schema of the catalog entry, at every depth. The entries
 * are the service's own (fixtures/kitCatalog.json) or a probe made of the
 * same vocabulary; the form is driven through its labeled controls.
 */

import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { OperationForm, askedFields } from "../components/OperationForm";
import type { ArgumentSchema, Refusal } from "../lib/editorTypes";
import {
  capturedReferences,
  control,
  entryOf,
  entryWith,
  jsonInputs,
  offeredBy,
  pick,
  renderForm,
} from "./formHarness";

const MONEY: ArgumentSchema = {
  anyOf: [
    { type: "number" },
    {
      type: "object",
      properties: { amount: { type: "number" }, currency: { type: "string" } },
      required: ["amount", "currency"],
      additionalProperties: false,
    },
  ],
  "x-shape": "money",
  description: "An amount.",
};

const SELECTOR: ArgumentSchema = {
  type: "object",
  additionalProperties: false,
  "x-shape": "role_selector",
  description: "Who the role names.",
  properties: {
    agent_id: { type: "string", "x-ref": { kind: "vendor" }, description: "A vendor." },
    product_id: { type: "string", "x-ref": { kind: "product" }, description: "A product." },
    local: { type: "boolean", description: "The local sink." },
  },
  "x-choice": [
    {
      required: true,
      options: [
        { label: "vendor", keys: ["agent_id"] },
        { label: "product", keys: ["product_id"], with: ["agent_id"] },
        { label: "local sink", keys: ["local"] },
      ],
    },
  ],
};

function refusal(reason: string, message: string, details: Record<string, unknown>): Refusal {
  return { reason, message, operation: "probe", index: 0, from_kit: null, details };
}

describe("OperationForm: the entry", () => {
  it("shows the summary, the required companions and the validation codes", () => {
    renderForm("delete_product");
    expect(screen.getByTestId("operation-form")).toHaveAttribute("data-op", "delete_product");
    expect(screen.getByTestId("operation-summary").textContent).toContain("Delete a product");
    expect(screen.getByTestId("operation-companions").textContent).toContain("rebind_map");
    const codes = screen.getByTestId("operation-codes").textContent ?? "";
    expect(codes).toContain("E_LINK_TARGET_MISSING");
    expect(codes).toContain("E_WORLD_MISSING_VENDOR");
  });

  it("ties a label to every control: its text is the dotted path, which the control carries", () => {
    const entry = entryOf("create_product_link");
    renderForm(entry);
    for (const name of Object.keys(entry.arguments.properties)) {
      const input = screen.getByLabelText(name);
      expect(input).toHaveAttribute("data-arg-path", name);
      expect(input).toBe(screen.getByTestId(`arg-${name}`));
      const label = document.querySelector(`label[for="${CSS.escape(input.id)}"]`);
      expect(label?.querySelector(".wb-field-name")?.textContent).toBe(name);
    }
    for (const name of entry.arguments.required) {
      expect(screen.getByTestId(`field-${name}`)).toHaveAttribute("data-required", "true");
      expect(screen.getByLabelText(name)).toHaveAttribute("aria-required", "true");
    }
    expect(screen.getByTestId("field-known")).toHaveAttribute("data-required", "false");
  });

  it("names a nested control by its whole path", async () => {
    const { user } = renderForm("create_pop");
    expect(control("own_funds.opening_amount")).toHaveAttribute("data-arg-path", "own_funds.opening_amount");
    await user.click(screen.getByRole("button", { name: "Add a row to spending_needs" }));
    expect(control("spending_needs.0.share")).toHaveAttribute("data-arg-path", "spending_needs.0.share");
    // The visible name is the last part; the rest is there for a reader of the label.
    const label = document.querySelector(`label[for="${CSS.escape(control("spending_needs.0.share").id)}"]`)!;
    expect(label.querySelector(".wb-field-name")?.textContent).toBe("share");
    expect(label.textContent).toBe("spending_needs.0.share");
  });

  it("says so when an operation takes no arguments", () => {
    renderForm(entryWith({}));
    expect(screen.getByTestId("operation-no-arguments")).toBeInTheDocument();
  });

  it("calls onCancel", async () => {
    const onCancel = vi.fn();
    const { user } = renderForm("set_scenario", { onCancel });
    await user.click(screen.getByTestId("operation-form-cancel"));
    expect(onCancel).toHaveBeenCalled();
  });
});

describe("OperationForm: single controls", () => {
  it("text, number, whole number, boolean: sends what was set and nothing else", async () => {
    const { user, submit } = renderForm(
      entryWith(
        {
          label: { type: "string", description: "A label." },
          rate: { type: "number", description: "A rate." },
          count: { type: "integer", description: "A count." },
          known: { type: "boolean", description: "Known." },
          skipped: { type: "string", description: "Not set." },
        },
        { required: ["label"] },
      ),
    );
    await user.type(control("label"), "  First  ");
    await user.type(control("rate"), "2.5");
    await user.type(control("count"), "40");
    await user.selectOptions(control("known"), "false");
    expect(await submit()).toEqual({ op: "probe", args: { label: "First", rate: 2.5, count: 40, known: false } });
  });

  it("refuses a fraction for a whole number and text that is no number", async () => {
    const { user, submit, onSubmit } = renderForm(
      entryWith({ count: { type: "integer", description: "A count." } }),
    );
    await user.type(control("count"), "1.5");
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-count")).toHaveTextContent("whole number");
    expect(control("count")).toHaveAttribute("aria-invalid", "true");
    // Editing the field clears its error.
    await user.clear(control("count"));
    expect(screen.queryByTestId("arg-error-count")).toBeNull();
    await user.type(control("count"), "2");
    expect(await submit()).toEqual({ op: "probe", args: { count: 2 } });
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });

  it("text that is no number is reported where it was typed, and the argument is not left out", async () => {
    // What the author typed in a number box is what the form holds: a slip
    // (`5e`, `3-`, a decimal comma) is not read as an empty box.
    const { user, submit, onSubmit } = renderForm(
      entryWith({
        label: { type: "string", description: "A label." },
        rate: { type: "number", description: "An optional rate." },
        count: { type: "integer", description: "An optional count." },
        price: MONEY,
      }),
    );
    for (const name of ["rate", "count", "price"]) {
      expect(control(name)).toHaveAttribute("type", "text");
    }
    expect(control("rate")).toHaveAttribute("inputmode", "decimal");
    expect(control("count")).toHaveAttribute("inputmode", "numeric");
    expect(control("price")).toHaveAttribute("inputmode", "decimal");
    await user.type(control("label"), "First");
    await user.type(control("rate"), "5e");
    expect(control("rate")).toHaveValue("5e");
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-rate")).toHaveTextContent("not a number");
    expect(control("rate")).toHaveAttribute("aria-invalid", "true");
    await user.clear(control("rate"));
    await user.type(control("rate"), "5e-2");
    await user.type(control("count"), "3-");
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-count")).toHaveTextContent("not a number");
    await user.clear(control("count"));
    await user.type(control("count"), "3");
    await user.type(control("price"), "0,5");
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-price")).toHaveTextContent("not a number");
    expect(onSubmit).not.toHaveBeenCalled();
    await user.clear(control("price"));
    await user.type(control("price"), ".5");
    expect(await submit()).toEqual({ op: "probe", args: { label: "First", rate: 0.05, count: 3, price: 0.5 } });
  });

  it("select: an enum is a real select with the listed values", async () => {
    const { user, submit } = renderForm("delete_product", { initialValues: { product_id: "prod_x" } });
    const select = control("on_reference") as HTMLSelectElement;
    expect(select.tagName).toBe("SELECT");
    expect(Array.from(select.options).map((o) => o.textContent)).toEqual([
      "(not set)",
      "refuse",
      "rebind",
      "remove_dependents",
      "cascade",
    ]);
    await user.selectOptions(select, "remove_dependents");
    expect((await submit())?.args).toEqual({ product_id: "prod_x", on_reference: "remove_dependents" });
  });

  it("money: a number, or {amount, currency}; 0 is a value; a currency needs its amount", async () => {
    const { user, submit } = renderForm(
      entryWith({ a: MONEY, b: MONEY, c: MONEY, d: MONEY }, { required: ["a"] }),
    );
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-a")).toHaveTextContent("required");
    await user.type(control("a"), "0");
    await user.type(control("b"), "12.5");
    await user.type(screen.getByLabelText("b currency"), "USD");
    await user.type(screen.getByLabelText("c currency"), "USD");
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-c")).toHaveTextContent("amount");
    await user.clear(screen.getByLabelText("c currency"));
    expect(await submit()).toEqual({ op: "probe", args: { a: 0, b: { amount: 12.5, currency: "USD" } } });
  });

  it("text that may arrive as a number is a text field and sends a string", async () => {
    const mcc: ArgumentSchema = {
      anyOf: [{ type: "string" }, { type: "integer" }],
      "x-shape": "text",
      description: "Four digits.",
    };
    const { user, submit } = renderForm(entryWith({ mcc, other: mcc }), { initialValues: { other: 5411 } });
    expect(control("mcc")).toHaveAttribute("type", "text");
    // It is text, not a number box: no keypad hint.
    expect(control("mcc")).not.toHaveAttribute("inputmode");
    // A number read from the document is shown as text.
    expect(control("other")).toHaveValue("5411");
    await user.type(control("mcc"), "0742");
    expect((await submit())?.args).toEqual({ mcc: "0742", other: "5411" });
  });

  it("a new id stays a text field and offers the unused id as a button, never unasked", async () => {
    const { user, submit } = renderForm("create_profile");
    const input = control("pipeline_profile_id") as HTMLInputElement;
    expect(input).toHaveAttribute("type", "text");
    expect(input).not.toHaveAttribute("role", "combobox");
    expect(input.value).toBe("");
    await user.click(screen.getByTestId("suggest-pipeline_profile_id"));
    expect(input.value).toBe("profile_1");
    expect(screen.queryByTestId("suggest-pipeline_profile_id")).toBeNull();
    expect(await submit()).toEqual({ op: "create_profile", args: { pipeline_profile_id: "profile_1" } });
  });

  it("offers a different unused id for each entity of one kind the form creates", async () => {
    const { user } = renderForm("kit_four_party_card_path");
    await user.click(screen.getByTestId("suggest-channel.vendor_id"));
    await user.click(screen.getByTestId("suggest-acquirer.vendor_id"));
    await user.click(screen.getByTestId("suggest-scheme.vendor_id"));
    const taken = ["channel", "acquirer", "scheme"].map((p) => (control(`${p}.vendor_id`) as HTMLInputElement).value);
    expect(new Set(taken).size).toBe(3);
    const existing = capturedReferences().vendor.map((v) => v.id);
    for (const id of taken) expect(existing).not.toContain(id);
  });

  it("raw JSON is the control of the open shape alone, and its parse error is shown", async () => {
    const { user, submit } = renderForm(
      entryWith({ filter: { type: "object", "x-open-shape": true, description: "Left open." } }),
    );
    const area = control("filter");
    expect(area.tagName).toBe("TEXTAREA");
    fireEvent.change(area, { target: { value: '{"need": "grocery"' } });
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-filter").textContent).toContain("not valid JSON");
    fireEvent.change(area, { target: { value: '{"need": "grocery"}' } });
    expect(screen.queryByTestId("arg-error-filter")).toBeNull();
    expect(await submit()).toEqual({ op: "probe", args: { filter: { need: "grocery" } } });
    await user.click(screen.getByTestId("operation-form-submit"));
  });

  it("a schema the catalog gives no shape gets no input, and the value it was opened with is kept", async () => {
    const { submit } = renderForm(entryWith({ bare: { type: "object", description: "No shape." } }), {
      initialValues: { bare: { kept: [1, 2] } },
    });
    expect(jsonInputs()).toHaveLength(0);
    expect(screen.getByTestId("field-bare")).toHaveAttribute("data-kind", "?");
    expect(await submit()).toEqual({ op: "probe", args: { bare: { kept: [1, 2] } } });
  });
});

describe("OperationForm: groups", () => {
  const entry = () =>
    entryWith(
      {
        own: {
          type: "object",
          additionalProperties: false,
          description: "Always there.",
          required: ["amount"],
          properties: {
            amount: MONEY,
            note: { type: "string", description: "A note." },
          },
        },
        fee: {
          type: "object",
          additionalProperties: false,
          description: "Optional as a whole.",
          required: ["payer"],
          properties: {
            payer: { type: "string", description: "Who pays." },
            share: { type: "number", description: "A share." },
          },
        },
      },
      { required: ["own"] },
    );

  it("a required group is a labeled group of fields that is always there", async () => {
    const { user, submit } = renderForm(entry());
    const group = screen.getByRole("group", { name: "own" });
    expect(group).toHaveAttribute("data-kind", "group");
    expect(group).toHaveAttribute("data-present", "true");
    expect(within(group).queryByRole("button", { name: "Remove own" })).toBeNull();
    // Its own required field is enforced.
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-own.amount")).toHaveTextContent("required");
    await user.type(control("own.amount"), "5");
    expect((await submit())?.args).toEqual({ own: { amount: 5 } });
  });

  it("an optional group is added and removed as a whole, and not sent when removed", async () => {
    const { user, submit } = renderForm(entry(), { initialValues: { own: { amount: 1 } } });
    const fee = screen.getByRole("group", { name: "fee" });
    expect(fee).toHaveAttribute("data-present", "false");
    expect(screen.queryByLabelText("fee.payer")).toBeNull();
    expect((await submit())?.args).toEqual({ own: { amount: 1 } });

    await user.click(screen.getByRole("button", { name: "Add fee" }));
    expect(fee).toHaveAttribute("data-present", "true");
    // Once added, what it requires is required.
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-fee.payer")).toHaveTextContent("required");
    await user.type(control("fee.payer"), "ctx.pop");
    await user.type(control("fee.share"), "0.5");
    expect((await submit())?.args).toEqual({ own: { amount: 1 }, fee: { payer: "ctx.pop", share: 0.5 } });

    await user.click(screen.getByRole("button", { name: "Remove fee" }));
    expect(screen.queryByLabelText("fee.payer")).toBeNull();
    expect((await submit())?.args).toEqual({ own: { amount: 1 } });
    // Added again, it starts empty.
    await user.click(screen.getByRole("button", { name: "Add fee" }));
    expect(control("fee.payer")).toHaveValue("");
  });

  it("a map whose keys are all fixed is a group: one field per key", async () => {
    const { user, submit } = renderForm("kit_channel");
    await user.selectOptions(control("message_pattern"), "single_message");
    await user.click(screen.getByRole("button", { name: "Add outgoing_intent_ids" }));
    const group = screen.getByRole("group", { name: "outgoing_intent_ids" });
    expect(group).toHaveAttribute("data-kind", "group");
    expect(within(group).queryByRole("button", { name: /Add a key/ })).toBeNull();
    await user.type(control("outgoing_intent_ids.Spend"), "Purchase");
    const call = await submit();
    // The form is not complete, so nothing is sent; the group's field was read.
    expect(call).toBeNull();
    expect(control("outgoing_intent_ids.Spend")).toHaveValue("Purchase");
  });

  it("starts from initial values at every depth", async () => {
    const { submit } = renderForm("create_pop", {
      initialValues: {
        pop_id: "pop_x",
        pop_label: "X",
        pop_count: 10,
        daily_onboard: 0.1,
        daily_active: 0.5,
        daily_transact_amount: { amount: 20, currency: "USD" },
        refund_to_purchase_ratio: 0,
        own_funds: {
          opening_amount: 100,
          daily_income: 0,
          custodian_product: { product_id: "prod_bank" },
          cash_share: 0.25,
        },
        spending_needs: [
          { geography: "domestic", category: "grocery", presence: "in_person", share: 1, avg_ticket: 12 },
        ],
        product_links: [{ product_id: "prod_card", known: true, opening_balance: 0 }],
      },
    });
    expect(control("own_funds.custodian_product.product_id")).toHaveValue("prod_bank");
    expect(control("own_funds.cash_share")).toHaveValue("0.25");
    expect(control("spending_needs.0.category")).toHaveValue("grocery");
    expect(control("product_links.0.known")).toHaveValue("true");
    expect(control("daily_transact_amount")).toHaveValue("20");
    expect(screen.getByLabelText("daily_transact_amount currency")).toHaveValue("USD");
    expect((await submit())?.args).toEqual({
      pop_id: "pop_x",
      pop_label: "X",
      pop_count: 10,
      daily_onboard: 0.1,
      daily_active: 0.5,
      daily_transact_amount: { amount: 20, currency: "USD" },
      refund_to_purchase_ratio: 0,
      own_funds: {
        opening_amount: 100,
        daily_income: 0,
        custodian_product: { product_id: "prod_bank" },
        cash_share: 0.25,
      },
      spending_needs: [
        { geography: "domestic", category: "grocery", presence: "in_person", share: 1, avg_ticket: 12 },
      ],
      product_links: [{ product_id: "prod_card", known: true, opening_balance: 0 }],
    });
  });
});

describe("OperationForm: lists", () => {
  it("rows are added and removed; each row is the control of the item", async () => {
    const { user, submit } = renderForm(
      entryWith({
        needs: {
          type: "array",
          description: "The needs.",
          items: {
            type: "object",
            additionalProperties: false,
            required: ["category"],
            description: "One need.",
            properties: {
              category: { type: "string", description: "A category." },
              share: { type: "number", description: "A share." },
            },
          },
        },
        triggers: { type: "array", description: "Ids.", items: { type: "string", description: "One id." } },
      }),
    );
    expect(screen.getByRole("group", { name: "needs" })).toHaveAttribute("data-count", "0");
    await user.click(screen.getByRole("button", { name: "Add a row to needs" }));
    await user.click(screen.getByRole("button", { name: "Add a row to needs" }));
    await user.type(control("needs.0.category"), "grocery");
    await user.type(control("needs.1.category"), "fuel");
    await user.type(control("needs.1.share"), "0.4");
    await user.click(screen.getByRole("button", { name: "Add a row to triggers" }));
    await user.click(screen.getByRole("button", { name: "Add a row to triggers" }));
    await user.type(control("triggers.0"), "Spend");
    // A row of plain text left empty is not sent.
    expect((await submit())?.args).toEqual({
      needs: [{ category: "grocery" }, { category: "fuel", share: 0.4 }],
      triggers: ["Spend"],
    });

    await user.click(screen.getByRole("button", { name: "Remove needs.0" }));
    expect(screen.getByRole("group", { name: "needs" })).toHaveAttribute("data-count", "1");
    // The remaining row moved up and kept what was typed.
    expect(control("needs.0.category")).toHaveValue("fuel");
    expect((await submit())?.args).toEqual({ needs: [{ category: "fuel", share: 0.4 }], triggers: ["Spend"] });
  });

  it("a row enforces what its item requires; a required list needs a row", async () => {
    const { user, submit } = renderForm("create_pop");
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-spending_needs")).toHaveTextContent("required");
    await user.click(screen.getByRole("button", { name: "Add a row to spending_needs" }));
    expect(screen.queryByTestId("arg-error-spending_needs")).toBeNull();
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-spending_needs.0.category")).toHaveTextContent("required");
  });

  it("a list with no row is not given, unless the author sends it as an empty list", async () => {
    const { user, submit } = renderForm(
      entryWith(
        { needs: { type: "array", description: "The needs.", items: { type: "string", description: "A need." } } },
        { required: ["needs"] },
      ),
    );
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-needs")).toHaveTextContent("required");
    await user.click(screen.getByLabelText("Send needs as an empty list"));
    expect(await submit()).toEqual({ op: "probe", args: { needs: [] } });
    // With a row the list is its rows; the choice is gone.
    await user.click(screen.getByRole("button", { name: "Add a row to needs" }));
    expect(screen.queryByLabelText("Send needs as an empty list")).toBeNull();
    await user.type(control("needs.0"), "grocery");
    expect(await submit()).toEqual({ op: "probe", args: { needs: ["grocery"] } });
  });

  it("a list that was given empty stays an empty list", async () => {
    const { submit } = renderForm(
      entryWith({ needs: { type: "array", description: "The needs.", items: { type: "string", description: "x" } } }),
      { initialValues: { needs: [] } },
    );
    expect(screen.getByLabelText("Send needs as an empty list")).toBeChecked();
    expect(await submit()).toEqual({ op: "probe", args: { needs: [] } });
  });

  it("a list of enum values is a multi-select", async () => {
    const { user, submit } = renderForm(
      entryWith({
        classes: {
          type: "array",
          description: "Accepted classes.",
          items: { type: "string", enum: ["GenericProduct", "RetailPayment-Card-Prepaid", "SinkProduct"] },
        },
      }),
    );
    const group = screen.getByRole("group", { name: "classes" });
    expect(group).toHaveAttribute("data-arg-path", "classes");
    expect(screen.getByTestId("field-classes")).toHaveAttribute("data-kind", "multi-select");
    expect(within(group).getAllByRole("checkbox")).toHaveLength(3);
    expect((await submit())?.args).toEqual({});
    // An option is named by the field and the value.
    await user.click(within(group).getByLabelText("classes: SinkProduct"));
    await user.click(within(group).getByLabelText("classes: GenericProduct"));
    // Sent in the order the schema lists them.
    expect((await submit())?.args).toEqual({ classes: ["GenericProduct", "SinkProduct"] });
    await user.click(within(group).getByLabelText("classes: SinkProduct"));
    expect((await submit())?.args).toEqual({ classes: ["GenericProduct"] });
  });
});

describe("OperationForm: maps", () => {
  const table: ArgumentSchema = {
    type: "object",
    description: "How the channel codes a purchase.",
    propertyNames: { type: "string", description: "A category." },
    additionalProperties: {
      type: "object",
      additionalProperties: false,
      required: ["mcc", "rate"],
      description: "One coding.",
      properties: {
        mcc: { type: "string", description: "Four digits." },
        rate: { type: "number", description: "A rate." },
      },
    },
    properties: {
      default: {
        type: "object",
        additionalProperties: false,
        required: ["mcc", "rate"],
        description: "The coding of every other category.",
        "x-required": true,
        properties: {
          mcc: { type: "string", description: "Four digits." },
          rate: { type: "number", description: "A rate." },
        },
      },
    },
  };

  it("shows the fixed key always, and key and value rows the author adds and removes", async () => {
    const { user, submit } = renderForm(entryWith({ coding_table: table }));
    const map = screen.getByRole("group", { name: "coding_table" });
    expect(map).toHaveAttribute("data-kind", "map");
    // The fixed key cannot be renamed or removed.
    const fixed = screen.getByTestId("map-fixed-coding_table.default");
    expect(within(fixed).queryByRole("button", { name: /Remove/ })).toBeNull();
    expect(screen.getByTestId("field-coding_table.default")).toHaveAttribute("data-required", "true");
    await user.type(control("coding_table.default.mcc"), "5999");
    await user.type(control("coding_table.default.rate"), "0.5");

    await user.click(screen.getByRole("button", { name: "Add a key to coding_table" }));
    await user.type(screen.getByLabelText("coding_table key 1"), "grocery");
    await user.type(control("coding_table.grocery.mcc"), "5411");
    await user.type(control("coding_table.grocery.rate"), "0.2");
    await user.click(screen.getByRole("button", { name: "Add a key to coding_table" }));
    await user.type(screen.getByLabelText("coding_table key 2"), "fuel");
    await user.type(control("coding_table.fuel.mcc"), "5541");
    await user.type(control("coding_table.fuel.rate"), "0");
    expect((await submit())?.args).toEqual({
      coding_table: {
        default: { mcc: "5999", rate: 0.5 },
        grocery: { mcc: "5411", rate: 0.2 },
        fuel: { mcc: "5541", rate: 0 },
      },
    });

    await user.click(screen.getByRole("button", { name: "Remove row 1 of coding_table" }));
    expect((await submit())?.args).toEqual({
      coding_table: { default: { mcc: "5999", rate: 0.5 }, fuel: { mcc: "5541", rate: 0 } },
    });
  });

  it("names what is wrong with a row: a value without its key, a key twice, a half-filled value", async () => {
    const { user, submit } = renderForm(entryWith({ coding_table: table }));
    await user.click(screen.getByRole("button", { name: "Add a key to coding_table" }));
    await user.type(control("coding_table.#1.mcc"), "5411");
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-coding_table.#1(key)")).toHaveTextContent("give the key");
    await user.type(screen.getByLabelText("coding_table key 1"), "default");
    // The row under the fixed key's name is that key's row, once its key
    // input is left; the focus follows the values to the fixed row.
    await user.tab();
    expect(control("coding_table.default.mcc")).toHaveValue("5411");
    expect(control("coding_table.default.mcc")).toHaveFocus();
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-coding_table.default.rate")).toHaveTextContent("required");
    await user.type(control("coding_table.default.rate"), "1");
    await user.click(screen.getByRole("button", { name: "Add a key to coding_table" }));
    await user.type(screen.getByLabelText("coding_table key 1"), "a");
    await user.click(screen.getByRole("button", { name: "Add a key to coding_table" }));
    await user.type(screen.getByLabelText("coding_table key 2"), "a");
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-coding_table.a#2(key)")).toHaveTextContent("twice");
  });

  it("an empty map is not sent, and a row with nothing in it neither", async () => {
    const { user, submit } = renderForm(entryWith({ coding_table: table }));
    await user.click(screen.getByRole("button", { name: "Add a key to coding_table" }));
    const call = await submit();
    expect(call?.args).toEqual({});
    // The fixed key marked required is named, not enforced.
    expect(screen.getByTestId("operation-form-warnings").textContent).toContain("coding_table.default");
  });

  it("a map of plain values: the key is picked, the value typed (clone_vendor)", async () => {
    const { user, submit } = renderForm("clone_vendor");
    const references = capturedReferences();
    const vendor = references.vendor[0].id;
    const own = references.product.filter((p) => p.vendor === vendor).map((p) => p.id);
    await pick(user, "vendor_id", vendor);
    await user.type(control("new_vendor_id"), "vendor_copy");
    await user.click(screen.getByRole("button", { name: "Add a key to product_id_map" }));
    // The key is a product picker narrowed by the vendor chosen above.
    expect(await offeredBy(user, "product_id_map key 1")).toEqual(own);
    await pick(user, "product_id_map key 1", own[0]);
    await user.type(control(`product_id_map.${own[0]}`), "prod_copy");
    expect(await submit()).toEqual({
      op: "clone_vendor",
      args: { vendor_id: vendor, new_vendor_id: "vendor_copy", product_id_map: { [own[0]]: "prod_copy" } },
    });
  });

  it("a fixed key with a condition is a fixed row only while the condition holds", async () => {
    const roles: ArgumentSchema = {
      type: "object",
      description: "Roles.",
      propertyNames: { type: "string", "x-new-id": "role", description: "A role name." },
      additionalProperties: { type: "string", description: "A product." },
      properties: {
        rail: {
          type: "string",
          description: "The funding rail.",
          "x-when": { kind: ["instrument"] },
          "x-required": { kind: ["instrument"] },
        },
      },
    };
    const { user, submit } = renderForm(
      entryWith({ kind: { type: "string", enum: ["instrument", "sink"], description: "Kind." }, roles }),
    );
    expect(screen.queryByLabelText("roles.rail")).toBeNull();
    // While it does not hold, the name is an ordinary authored key.
    await user.click(screen.getByRole("button", { name: "Add a key to roles" }));
    await user.type(screen.getByLabelText("roles key 1"), "rail");
    await user.type(control("roles.rail"), "prod_rail");
    expect(screen.getByRole("group", { name: "roles" })).toHaveAttribute("data-count", "1");
    expect((await submit())?.args).toEqual({ roles: { rail: "prod_rail" } });
    // When it starts to hold, the row typed by hand is the fixed row.
    await user.selectOptions(control("kind"), "instrument");
    expect(screen.getByTestId("map-fixed-roles.rail")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "roles" })).toHaveAttribute("data-count", "0");
    expect(control("roles.rail")).toHaveValue("prod_rail");
    expect(screen.getByTestId("field-roles.rail")).toHaveAttribute("data-required-by", "hint");
    expect((await submit())?.args).toEqual({ kind: "instrument", roles: { rail: "prod_rail" } });
  });
});

describe("OperationForm: pickers", () => {
  it("is a combobox that offers the entries of the draft; choosing one writes its id", async () => {
    const { user, submit } = renderForm("create_product_link");
    const references = capturedReferences();
    const input = control("pop_id");
    expect(input).toHaveAttribute("role", "combobox");
    expect(input).toHaveAttribute("aria-expanded", "false");
    expect(await offeredBy(user, "pop_id")).toEqual(references.pop.map((p) => p.id));
    await pick(user, "pop_id", references.pop[0].id);
    expect(input).toHaveValue(references.pop[0].id);
    expect(input).toHaveAttribute("data-listed", "true");
    // A product picker offers the classes the argument accepts.
    const mark = entryOf("create_product_link").arguments.properties.product_id["x-ref"]!;
    const accepted = references.product.filter((p) => mark.classes!.includes(p.product_class as string));
    expect(accepted.length).toBeGreaterThan(0);
    expect(accepted.length).toBeLessThan(references.product.length);
    expect(await offeredBy(user, "product_id")).toEqual(accepted.map((p) => p.id));
    await pick(user, "product_id", accepted[0].id);
    const call = await submit();
    expect(call?.args).toMatchObject({ pop_id: references.pop[0].id, product_id: accepted[0].id });
  });

  it("is operable by keyboard: arrows move, Enter takes the entry, Escape closes the list", async () => {
    const { user, submit, onSubmit } = renderForm("rename_pop");
    const pops = capturedReferences().pop.map((p) => p.id);
    const input = control("pop_id");
    await user.click(input);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).toBeNull();
    await user.keyboard("{ArrowDown}");
    expect(screen.getByRole("listbox", { name: "Entries for pop_id" })).toBeInTheDocument();
    expect(input).toHaveAttribute("aria-expanded", "true");
    const first = within(screen.getByRole("listbox")).getAllByRole("option")[0];
    expect(input).toHaveAttribute("aria-activedescendant", first.id);
    await user.keyboard("{Enter}");
    // Enter took the entry; it did not submit the form.
    expect(onSubmit).not.toHaveBeenCalled();
    expect(input).toHaveValue(pops[0]);
    expect(screen.queryByRole("listbox")).toBeNull();
    await user.type(control("new_pop_id"), "pop_renamed");
    expect((await submit())?.args).toEqual({ pop_id: pops[0], new_pop_id: "pop_renamed" });
  });

  it("narrows the list by what is typed, and keeps an id that is not listed", async () => {
    const { user, submit } = renderForm("rename_vendor");
    const vendors = capturedReferences().vendor.map((v) => v.id);
    const input = control("vendor_id");
    await user.type(input, vendors[1]);
    const shown = within(screen.getByRole("listbox")).getAllByRole("option").map((o) => o.getAttribute("data-value"));
    expect(shown).toContain(vendors[1]);
    expect(shown.length).toBeLessThan(vendors.length);
    await user.clear(input);
    await user.type(input, "vendor_made_earlier_in_the_batch");
    expect(input).toHaveAttribute("data-listed", "false");
    expect(screen.getByTestId("unlisted-vendor_id")).toBeInTheDocument();
    await user.type(control("new_vendor_id"), "vendor_new");
    expect((await submit())?.args).toEqual({
      vendor_id: "vendor_made_earlier_in_the_batch",
      new_vendor_id: "vendor_new",
    });
  });

  it("with no entry to offer it is a text field", () => {
    renderForm("create_vendor", { references: { vendor: [], product: [], region: [], context_role: [] } });
    const region = control("region_id");
    expect(region).not.toHaveAttribute("role", "combobox");
    expect(region).toHaveAttribute("type", "text");
    expect(region).toHaveAttribute("data-entries", "0");
  });

  it("reads a scope from the form by the lookup rule: the enclosing object, then outward", async () => {
    const { user } = renderForm("create_product");
    const references = capturedReferences();
    const profiles = [...new Set(references.container.map((c) => c.profile as string))];
    const openable = (profile: string) =>
      references.container.filter((c) => c.profile === profile && c.context_scoped === false).map((c) => c.id);
    await user.click(screen.getByRole("button", { name: "Add a row to value_container_balances" }));
    // No profile yet: no filter.
    const all = await offeredBy(user, "value_container_balances.0.container_ref");
    expect(all).toEqual([...new Set(references.container.filter((c) => c.context_scoped === false).map((c) => c.id))]);
    // The row has no `pipeline_profile_id`: it is the one of the operation.
    await pick(user, "pipeline_profile_id", profiles[0]);
    expect(await offeredBy(user, "value_container_balances.0.container_ref")).toEqual(openable(profiles[0]));
    await user.clear(control("pipeline_profile_id"));
    await pick(user, "pipeline_profile_id", profiles[1]);
    expect(await offeredBy(user, "value_container_balances.0.container_ref")).toEqual(openable(profiles[1]));
  });

  it("offers the context references and the contract tokens a mark adds", async () => {
    const { user } = renderForm("set_demand_parties");
    const offered = await offeredBy(user, "debtor_role");
    expect(offered).toEqual(expect.arrayContaining(["ctx.pop", "ctx.instrument", "load_payer"]));
    expect(offered).toEqual(expect.arrayContaining(capturedReferences().role.map((r) => r.id)));
  });

  it("offers the keys typed in the map a mark names, and nothing of the draft for a product the call creates", async () => {
    const { user } = renderForm("create_product");
    await user.type(control("product_id"), "prod_new");
    await user.click(screen.getByRole("button", { name: "Add a row to claims" }));
    // Nothing typed in entity_roles yet, and the new product binds no role: a text field.
    expect(control("claims.0.custodian_role")).not.toHaveAttribute("role", "combobox");
    await user.click(screen.getByRole("button", { name: "Add a key to entity_roles" }));
    await user.type(screen.getByLabelText("entity_roles key 1"), "my_bank");
    expect(await offeredBy(user, "claims.0.custodian_role")).toEqual(["my_bank"]);
    await pick(user, "claims.0.custodian_role", "my_bank");
    expect(control("claims.0.custodian_role")).toHaveValue("my_bank");
  });

  it("renders a product with its vendor as one picker that fills the vendor", async () => {
    const { user, submit } = renderForm("create_channel_link");
    const references = capturedReferences();
    const channel = references.product.find((p) => p.product_class === "SinkChannelProduct")!;
    // The vendor part sits in the product's field, not as a field of its own.
    const field = screen.getByTestId("field-product_id");
    expect(within(field).getByTestId("pair-product_id")).toContainElement(control("vendor_id"));
    expect(screen.getAllByTestId("field-vendor_id")).toHaveLength(1);
    await pick(user, "pop_id", references.pop[0].id);
    await pick(user, "product_id", channel.id);
    expect(control("vendor_id")).toHaveValue(channel.vendor as string);
    await user.type(control("spend_share"), "0.5");
    expect((await submit())?.args).toEqual({
      pop_id: references.pop[0].id,
      product_id: channel.id,
      vendor_id: channel.vendor,
      spend_share: 0.5,
    });
  });

  it("a vendor chosen first narrows the product list; a typed product drops a vendor that was the old entry's", async () => {
    const { user } = renderForm("rename_product");
    const references = capturedReferences();
    const [first, second] = references.product;
    await pick(user, "vendor_id", second.vendor as string);
    expect(await offeredBy(user, "product_id")).toEqual(
      references.product.filter((p) => p.vendor === second.vendor).map((p) => p.id),
    );
    await pick(user, "product_id", second.id);
    expect(control("vendor_id")).toHaveValue(second.vendor as string);
    // Another id typed over the picked one: the vendor was that entry's, so it goes.
    await user.clear(control("product_id"));
    expect(control("vendor_id")).toHaveValue("");
    expect(await offeredBy(user, "product_id")).toEqual(references.product.map((p) => p.id));
    await pick(user, "product_id", first.id);
    expect(control("vendor_id")).toHaveValue(first.vendor as string);
  });

  it("the same pair works nested, in a group and in a row", async () => {
    const { user } = renderForm("create_pop");
    const references = capturedReferences();
    const bank = references.product.find((p) => p.product_class === "CustodianProduct")!;
    const card = references.product.find((p) => p.instrument === true)!;
    await user.click(screen.getByRole("button", { name: "Add own_funds.custodian_product" }));
    expect(await offeredBy(user, "own_funds.custodian_product.product_id")).toEqual(
      references.product.filter((p) => p.product_class === "CustodianProduct").map((p) => p.id),
    );
    await pick(user, "own_funds.custodian_product.product_id", bank.id);
    expect(control("own_funds.custodian_product.vendor_id")).toHaveValue(bank.vendor as string);
    await user.click(screen.getByRole("button", { name: "Add a row to product_links" }));
    await pick(user, "product_links.0.product_id", card.id);
    expect(control("product_links.0.vendor_id")).toHaveValue(card.vendor as string);
  });
});

describe("OperationForm: alternatives", () => {
  it("a role selector is a choice of selector kind followed by its picker", async () => {
    const { user, submit } = renderForm(entryWith({ selector: SELECTOR }, { required: ["selector"] }));
    const references = capturedReferences();
    const kind = screen.getByLabelText("selector selector kind") as HTMLSelectElement;
    expect(Array.from(kind.options).map((o) => o.textContent)).toEqual([
      "(choose one)",
      "vendor",
      "product",
      "local sink",
    ]);
    // Nothing chosen: no picker, and the form says a choice is asked for.
    expect(screen.queryByLabelText("selector.agent_id")).toBeNull();
    expect(screen.queryByLabelText("selector.product_id")).toBeNull();
    expect(screen.getByTestId("operation-form-warnings").textContent).toContain("choose one of: vendor, product, local sink");

    await user.selectOptions(kind, "product");
    expect(control("selector.product_id")).toHaveAttribute("role", "combobox");
    await pick(user, "selector.product_id", references.product[0].id);
    expect((await submit())?.args).toEqual({ selector: { product_id: references.product[0].id } });

    // The vendor may accompany a product; alone it is the vendor kind.
    await pick(user, "selector.agent_id", references.vendor[0].id);
    expect((await submit())?.args).toEqual({
      selector: { product_id: references.product[0].id, agent_id: references.vendor[0].id },
    });
    await user.selectOptions(kind, "vendor");
    expect(screen.queryByLabelText("selector.product_id")).toBeNull();
    // The key of the other alternative is not sent.
    expect((await submit())?.args).toEqual({ selector: { agent_id: references.vendor[0].id } });

    // An alternative whose only key is a flag has no control: choosing it sends true.
    await user.selectOptions(kind, "local sink");
    expect(screen.queryByLabelText("selector.agent_id")).toBeNull();
    expect(screen.queryByLabelText("selector.local")).toBeNull();
    expect((await submit())?.args).toEqual({ selector: { local: true } });
  });

  it("the service's own role selector is that control (set_role_binding)", async () => {
    const { user, submit } = renderForm("set_role_binding");
    const references = capturedReferences();
    const product = references.product[0];
    await pick(user, "product_id", product.id);
    // The role picker offers the roles that product binds.
    const bound = references.role.filter((r) => r.product === product.id).map((r) => r.id);
    expect(await offeredBy(user, "role")).toEqual(bound);
    await user.type(control("role"), "new_role");
    expect(screen.getByRole("group", { name: "selector" })).toHaveAttribute("data-shape", "role_selector");
    await user.selectOptions(screen.getByLabelText("selector selector kind"), "product");
    await pick(user, "selector.product_id", references.product[1].id);
    expect((await submit())?.args).toEqual({
      product_id: product.id,
      vendor_id: product.vendor,
      role: "new_role",
      selector: { product_id: references.product[1].id },
    });
  });

  it("a top-level choice: set or remove (bind_pipeline_profile)", async () => {
    const { user, submit } = renderForm("bind_pipeline_profile");
    const references = capturedReferences();
    const choice = screen.getByLabelText("bind / remove") as HTMLSelectElement;
    expect(screen.getByTestId("choice-(choice)")).toHaveAttribute("data-required", "true");
    expect(screen.queryByLabelText("pipeline_profile_id")).toBeNull();
    expect(screen.queryByLabelText("unbind")).toBeNull();
    await user.type(control("product_id"), "prod_x");
    await user.selectOptions(choice, "bind");
    await pick(user, "pipeline_profile_id", references.profile[0].id);
    expect((await submit())?.args).toEqual({ product_id: "prod_x", pipeline_profile_id: references.profile[0].id });
    await user.selectOptions(choice, "remove");
    expect(screen.queryByLabelText("pipeline_profile_id")).toBeNull();
    expect((await submit())?.args).toEqual({ product_id: "prod_x", unbind: true });
  });

  it("an optional choice may be left as it is; a nested choice is named by its group", async () => {
    const side: ArgumentSchema = {
      type: "object",
      additionalProperties: false,
      description: "Where it comes from.",
      properties: {
        container_ref: { type: "string", description: "A container." },
        claim: { type: "string", description: "A claim." },
        occurrence: { type: "integer", description: "Which one." },
      },
      "x-choice": [
        {
          required: false,
          options: [
            { label: "container", keys: ["container_ref"], with: ["occurrence"] },
            { label: "claim", keys: ["claim"] },
          ],
        },
      ],
    };
    const { user, submit } = renderForm(entryWith({ source: side }, { required: ["source"] }));
    const choice = screen.getByLabelText("source: container / claim") as HTMLSelectElement;
    expect(choice.options[0].textContent).toBe("(leave as it is)");
    expect(screen.queryByTestId("operation-form-warnings")).toBeNull();
    expect((await submit())?.args).toEqual({ source: {} });
    await user.selectOptions(choice, "container");
    await user.type(control("source.container_ref"), "vault");
    await user.type(control("source.occurrence"), "1");
    expect((await submit())?.args).toEqual({ source: { container_ref: "vault", occurrence: 1 } });
    await user.selectOptions(choice, "claim");
    expect(screen.queryByLabelText("source.occurrence")).toBeNull();
    // The keys of the chosen alternative are given together: named when empty.
    expect(screen.getByTestId("operation-form-warnings").textContent).toContain("source.claim");
    expect((await submit())?.args).toEqual({ source: {} });
  });

  it("starts on the alternative the initial values hold", () => {
    renderForm(entryWith({ selector: SELECTOR }), { initialValues: { selector: { local: true } } });
    expect(screen.getByLabelText("selector selector kind")).toHaveValue("local sink");
  });
});

describe("OperationForm: conditions", () => {
  const entry = () =>
    entryWith(
      {
        kind: { type: "string", enum: ["channel", "sink"], description: "The class." },
        pattern: {
          type: "string",
          enum: ["single", "dual"],
          description: "The pattern.",
          "x-when": { kind: ["channel"] },
          "x-required": { kind: ["channel"] },
        },
        delay: {
          type: "integer",
          description: "Days.",
          "x-when": { kind: ["channel"], pattern: ["dual"] },
          "x-required": { kind: ["channel"], pattern: ["dual"] },
        },
        bank: { type: "string", description: "A custodian." },
        share: { type: "number", description: "A share.", "x-required": { bank: true } },
        always: { type: "string", description: "Asked for always.", "x-required": true },
      },
      { required: ["kind"] },
    );

  it("x-when hides a field and does not send it", async () => {
    const { user, submit } = renderForm(entry());
    expect(screen.queryByLabelText("pattern")).toBeNull();
    expect(screen.queryByLabelText("delay")).toBeNull();
    await user.selectOptions(control("kind"), "channel");
    await user.selectOptions(control("pattern"), "dual");
    await user.type(control("delay"), "2");
    expect((await submit())?.args).toEqual({ kind: "channel", pattern: "dual", delay: 2 });
    // The pattern changes: what depended on it is gone, typed or not.
    await user.selectOptions(control("pattern"), "single");
    expect(screen.queryByLabelText("delay")).toBeNull();
    expect((await submit())?.args).toEqual({ kind: "channel", pattern: "single" });
    // A hidden argument does not satisfy a condition either.
    await user.selectOptions(control("pattern"), "dual");
    await user.selectOptions(control("kind"), "sink");
    expect(screen.queryByLabelText("pattern")).toBeNull();
    expect(screen.queryByLabelText("delay")).toBeNull();
    expect((await submit())?.args).toEqual({ kind: "sink" });
  });

  it("marks what is required before submit: required, x-required true, and x-required while its condition holds", async () => {
    const { user, submit, onSubmit } = renderForm(entry());
    expect(screen.getByTestId("field-kind")).toHaveAttribute("data-required-by", "schema");
    expect(screen.getByTestId("field-always")).toHaveAttribute("data-required-by", "hint");
    expect(control("always")).toHaveAttribute("aria-required", "true");
    expect(screen.getByTestId("field-share")).toHaveAttribute("data-required", "false");
    await user.type(control("bank"), "prod_bank");
    expect(screen.getByTestId("field-share")).toHaveAttribute("data-required-by", "hint");
    await user.selectOptions(control("kind"), "channel");
    expect(screen.getByTestId("field-pattern")).toHaveAttribute("data-required-by", "hint");

    // Named before submit, as a status; only `required` stops the submit.
    const pending = screen.getByTestId("operation-form-warnings");
    expect(pending).toHaveAttribute("role", "status");
    const named = () => screen.getAllByTestId("form-warning").map((li) => li.getAttribute("data-path"));
    expect(named()).toEqual(["pattern", "share", "always"]);
    const call = await submit();
    expect(call?.args).toEqual({ kind: "channel", bank: "prod_bank" });
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("operation-form-warnings")).toHaveAttribute("role", "alert");
    expect(screen.getByTestId("operation-form-warnings")).toHaveAttribute("data-submitted", "true");

    await user.type(control("share"), "0");
    await user.type(control("always"), "x");
    await user.selectOptions(control("pattern"), "single");
    expect(screen.queryByTestId("operation-form-warnings")).toBeNull();
  });

  it("does not submit while a required argument is missing, and says which", async () => {
    const { user, submit } = renderForm("create_product_link");
    await user.type(control("pop_id"), "pop_main");
    expect(await submit()).toBeNull();
    expect(screen.getByTestId("arg-error-product_id")).toHaveTextContent("required");
    expect(screen.queryByTestId("arg-error-pop_id")).toBeNull();
    expect(screen.getByTestId("operation-form-errors")).toHaveTextContent("1 field");
  });

  it("x-any-of marks the group and names it while none of its keys is given", async () => {
    const { user, submit } = renderForm(
      entryWith(
        {
          kind: { type: "string", enum: ["warning", "penalty"], description: "The step." },
          count_cost: { type: "number", description: "Per count." },
          percentage: { type: "number", description: "Of the amount." },
          fixed: { type: "number", description: "A fixed amount.", "x-when": { kind: ["penalty"] } },
          rate: { type: "number", description: "A rate.", "x-when": { kind: ["penalty"] } },
        },
        {
          "x-any-of": [
            { keys: ["count_cost", "percentage"], text: "a fee needs a price" },
            { keys: ["fixed", "rate"], text: "a penalty needs an amount", when: { kind: ["penalty"] } },
          ],
        },
      ),
    );
    const notes = () => screen.getAllByTestId("any-of-(arguments)");
    expect(notes()).toHaveLength(1);
    expect(notes()[0]).toHaveTextContent("At least one of count_cost, percentage: a fee needs a price");
    expect(notes()[0]).toHaveAttribute("data-missing", "true");
    expect(screen.getByTestId("operation-form-warnings")).toHaveTextContent("a fee needs a price");
    // It does not stop the submit.
    expect((await submit())?.args).toEqual({});
    await user.type(control("percentage"), "0");
    expect(notes()[0]).toHaveAttribute("data-missing", "false");
    expect(screen.queryByTestId("operation-form-warnings")).toBeNull();
    // An entry with `when` applies only while its condition holds.
    await user.selectOptions(control("kind"), "penalty");
    expect(notes()).toHaveLength(2);
    expect(screen.getByTestId("operation-form-warnings")).toHaveTextContent("a penalty needs an amount");
    await user.type(control("rate"), "0.1");
    expect(screen.queryByTestId("operation-form-warnings")).toBeNull();
  });

  it("shows the hint of an argument the kit reads from the draft when it is left empty", () => {
    renderForm(
      entryWith({
        spend: {
          type: "string",
          description: "The purchase id.",
          "x-from-document": "the id the routes of the document deliver",
        },
      }),
    );
    expect(within(screen.getByTestId("field-spend")).getByTestId("from-document")).toHaveTextContent(
      "Left empty: the id the routes of the document deliver",
    );
    expect(control("spend")).toHaveAccessibleDescription(/Left empty: the id the routes/);
  });
});

describe("OperationForm: money facts", () => {
  const entry = () =>
    entryWith(
      {
        vendor_id: { type: "string", "x-new-id": "vendor", description: "The vendor." },
        cash: {
          type: "number",
          description: "Opening cash.",
          "x-money-fact": { amount: "Custodian cash", required: "always" },
        },
        scheme: {
          type: "object",
          additionalProperties: false,
          description: "The scheme.",
          properties: {
            settlement_opening_amount: {
              type: "number",
              description: "The opening of the settlement container.",
              "x-money-fact": { amount: "Scheme settlement container", required: "always" },
            },
            receipt: {
              type: "number",
              description: "The receipt opening.",
              "x-money-fact": { amount: "Path-sink or rail vault", required: "conditional", condition: "with a fee" },
            },
          },
        },
      },
      { required: ["vendor_id", "scheme"] },
    );

  it("marks a fact required always before submit, also when `required` does not list it", () => {
    renderForm(entry());
    const cash = screen.getByTestId("field-cash");
    expect(cash).toHaveAttribute("data-required", "true");
    expect(cash).toHaveAttribute("data-required-by", "money-fact");
    expect(control("cash")).toHaveAttribute("aria-required", "true");
    expect(screen.getByTestId("money-fact-cash")).toHaveTextContent("required money fact");
    expect(screen.getByTestId("money-fact-cash")).toHaveAttribute("data-required", "always");
    expect(within(cash).getByTestId("money-fact-text")).toHaveTextContent("Custodian cash");
    const nested = screen.getByTestId("field-scheme.settlement_opening_amount");
    expect(nested).toHaveAttribute("data-required-by", "money-fact");
    expect(control("scheme.settlement_opening_amount")).toHaveAttribute("data-arg-path", "scheme.settlement_opening_amount");
  });

  it("shows the condition of a fact required only in some cases, and does not ask for it", () => {
    renderForm(entry());
    const receipt = screen.getByTestId("field-scheme.receipt");
    expect(receipt).toHaveAttribute("data-required", "false");
    expect(screen.getByTestId("money-fact-scheme.receipt")).toHaveAttribute("data-required", "conditional");
    expect(within(receipt).getByTestId("money-fact-text")).toHaveTextContent(
      "Money fact, required with a fee: Path-sink or rail vault.",
    );
  });

  it("names every missing fact when the author submits, and does not block: the kit's refusal is the judge", async () => {
    const { user, submit, onSubmit } = renderForm(entry());
    await user.type(control("vendor_id"), "vendor_x");
    const facts = () =>
      screen
        .getAllByTestId("form-warning")
        .filter((li) => li.getAttribute("data-kind") === "money-fact")
        .map((li) => li.textContent);
    expect(facts()).toEqual([
      "cash: required money fact (Custodian cash)",
      "scheme.settlement_opening_amount: required money fact (Scheme settlement container)",
    ]);
    const call = await submit();
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(call?.args).toEqual({ vendor_id: "vendor_x", scheme: {} });
    const warning = screen.getByRole("alert");
    expect(warning).toHaveAttribute("data-testid", "operation-form-warnings");
    expect(warning).toHaveTextContent("cash: required money fact (Custodian cash)");
    expect(warning).toHaveTextContent("scheme.settlement_opening_amount: required money fact");

    // 0 is a value: a fact given as 0 is given.
    await user.type(control("cash"), "0");
    await user.type(control("scheme.settlement_opening_amount"), "0");
    expect(screen.queryByTestId("operation-form-warnings")).toBeNull();
    expect((await submit())?.args).toEqual({
      vendor_id: "vendor_x",
      cash: 0,
      scheme: { settlement_opening_amount: 0 },
    });
  });

  it("a fact inside a group that is not added is not asked for", async () => {
    const { user } = renderForm(
      entryWith({
        fee: {
          type: "object",
          additionalProperties: false,
          description: "A fee.",
          properties: {
            payer: {
              type: "string",
              description: "Who pays.",
              "x-money-fact": { amount: "Fee", required: "always" },
            },
          },
        },
      }),
    );
    expect(screen.queryByTestId("operation-form-warnings")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Add fee" }));
    expect(screen.getByTestId("operation-form-warnings")).toHaveTextContent("fee.payer: required money fact (Fee)");
  });

  it("the kits of the service carry the marks (kit_four_party_card_path, kit_prepaid_issuer)", () => {
    renderForm("kit_four_party_card_path");
    expect(screen.getByTestId("field-scheme.settlement_opening_amount")).toHaveAttribute(
      "data-required-by",
      "money-fact",
    );
    expect(screen.getByTestId("operation-form-warnings")).toHaveTextContent(
      "scheme.settlement_opening_amount: required money fact (Scheme settlement container)",
    );
  });
});

describe("OperationForm: candidates of a refused kit", () => {
  const entry = () =>
    entryWith(
      {
        spend_intent_id: {
          type: "string",
          description: "The purchase id.",
          "x-from-document": "the id the routes deliver",
        },
        instrument_intents: {
          type: "object",
          additionalProperties: false,
          description: "Ids at the instrument.",
          properties: { refund: { type: "string", description: "The refund id." } },
        },
        instrument_roles: {
          type: "object",
          description: "Roles routes read from the instrument.",
          propertyNames: { type: "string", "x-new-id": "role", description: "A role name." },
          additionalProperties: SELECTOR,
        },
        missing_one: { type: "string", description: "No candidate." },
      },
      {},
      "kit_probe",
    );
  const asked = refusal("missing_argument", "kit_probe: the document does not give one answer", {
    missing: ["spend_intent_id", "instrument_intents.refund", "instrument_roles.processor", "missing_one"],
    candidates: {
      spend_intent_id: ["Purchase", "Card-Purchase"],
      "instrument_intents.refund": ["Refund", "Card-Refund"],
      "instrument_roles.processor": [{ product_id: "prod_a" }, { product_id: "prod_b", agent_id: "vendor_b" }],
      missing_one: [],
    },
  });

  it("reads the paths, the candidates and the message off the refusal", () => {
    const fields = askedFields(asked);
    expect(Object.keys(fields)).toEqual([
      "spend_intent_id",
      "instrument_intents.refund",
      "instrument_roles.processor",
      "missing_one",
    ]);
    expect(fields.spend_intent_id.candidates).toEqual(["Purchase", "Card-Purchase"]);
    expect(fields.missing_one).toEqual({ message: asked.message, candidates: [] });
    expect(askedFields(null)).toEqual({});
    const fact = askedFields(
      refusal("missing_money_fact", "kit: these facts were not given", {
        missing: ["scheme.settlement_opening_amount"],
        facts: ["the opening of the scheme settlement container"],
      }),
    );
    expect(fact["scheme.settlement_opening_amount"]).toEqual({
      message: "Not given: the opening of the scheme settlement container",
      candidates: null,
    });
    expect(Object.keys(askedFields(refusal("invalid_argument", "bad", { argument: "names.fee_id" })))).toEqual([
      "names.fee_id",
    ]);
  });

  it("puts the form back on the fields, offers the candidates, and sends the author's choice", async () => {
    const view = renderForm(entry(), { initialValues: { spend_intent_id: "" } });
    const { user, submit } = view;
    expect(screen.queryByLabelText("instrument_intents.refund")).toBeNull();
    view.rerender({ refusal: asked });

    expect(screen.getByTestId("operation-form-refusal")).toHaveAttribute("data-reason", "missing_argument");
    expect(screen.getByTestId("operation-form-refusal-message")).toHaveTextContent("does not give one answer");
    // The group is added, and the map has a row for the role it did not have.
    expect(control("instrument_intents.refund")).toBeInTheDocument();
    expect(screen.getByLabelText("instrument_roles key 1")).toHaveValue("processor");
    expect(control("spend_intent_id")).toHaveFocus();

    const spend = within(screen.getByRole("group", { name: "Candidates for spend_intent_id" }));
    expect(spend.getAllByRole("button").map((b) => b.textContent)).toEqual(["Purchase", "Card-Purchase"]);
    await user.click(spend.getByRole("button", { name: "Card-Purchase" }));
    expect(control("spend_intent_id")).toHaveValue("Card-Purchase");
    expect(spend.getByRole("button", { name: "Card-Purchase" })).toHaveAttribute("aria-pressed", "true");

    await user.click(
      within(screen.getByRole("group", { name: "Candidates for instrument_intents.refund" })).getByRole("button", {
        name: "Refund",
      }),
    );
    // A candidate may be a role selector: it fills the kind and the picker.
    const roles = within(screen.getByRole("group", { name: "Candidates for instrument_roles.processor" }));
    expect(roles.getAllByRole("button").map((b) => b.textContent)).toEqual([
      "product prod_a",
      "product prod_b, vendor vendor_b",
    ]);
    await user.click(roles.getByRole("button", { name: "product prod_b, vendor vendor_b" }));
    expect(screen.getByLabelText("instrument_roles.processor selector kind")).toHaveValue("product");
    expect(control("instrument_roles.processor.product_id")).toHaveValue("prod_b");

    // An empty candidate list: the field is required, with the refusal's message.
    const none = screen.getByTestId("field-missing_one");
    expect(none).toHaveAttribute("data-required-by", "asked");
    expect(within(none).getByTestId("asked-missing_one")).toHaveTextContent("does not give one answer");
    expect(within(none).queryByRole("group", { name: /Candidates/ })).toBeNull();
    await user.type(control("missing_one"), "typed");

    expect(await submit()).toEqual({
      op: "kit_probe",
      args: {
        spend_intent_id: "Card-Purchase",
        instrument_intents: { refund: "Refund" },
        instrument_roles: { processor: { product_id: "prod_b", agent_id: "vendor_b" } },
        missing_one: "typed",
      },
    });
  });

  it("moves the focus to the first field asked for, also when the refusal made the form add it", () => {
    const view = renderForm(entry());
    view.rerender({
      refusal: refusal("missing_argument", "asked", {
        missing: ["instrument_roles.processor"],
        candidates: { "instrument_roles.processor": [{ product_id: "prod_a" }, { product_id: "prod_b" }] },
      }),
    });
    // The row did not exist before the refusal; its first control has the focus.
    const row = screen.getByRole("group", { name: "instrument_roles.processor" });
    expect(row).toContainElement(document.activeElement as HTMLElement);
  });

  it("a delete with rebind: the map has the fixed key for every reference, a group of pickers", async () => {
    const { user, submit } = renderForm("delete_product");
    const products = capturedReferences().product;
    await pick(user, "product_id", products[0].id);
    // The map belongs to the rebind path alone.
    expect(screen.queryByRole("group", { name: "rebind_map" })).toBeNull();
    await user.selectOptions(control("on_reference"), "rebind");
    const map = screen.getByRole("group", { name: "rebind_map" });
    expect(map).toHaveAttribute("data-kind", "map");
    await pick(user, "rebind_map.*.product_id", products[1].id);
    expect(control("rebind_map.*.vendor_id")).toHaveValue(products[1].vendor as string);
    expect(jsonInputs()).toHaveLength(0);
    expect((await submit())?.args).toEqual({
      product_id: products[0].id,
      vendor_id: products[0].vendor,
      on_reference: "rebind",
      rebind_map: { "*": { product_id: products[1].id, vendor_id: products[1].vendor } },
    });
    await user.selectOptions(control("on_reference"), "cascade");
    expect((await submit())?.args).toEqual({
      product_id: products[0].id,
      vendor_id: products[0].vendor,
      on_reference: "cascade",
    });
  });

  it("the author may give another value than the candidates", async () => {
    const view = renderForm(entry());
    view.rerender({ refusal: asked });
    await view.user.type(control("spend_intent_id"), "My-Purchase");
    expect((await view.submit())?.args).toMatchObject({ spend_intent_id: "My-Purchase" });
  });

  it("names a path the form has no field for", () => {
    const view = renderForm(entry());
    view.rerender({
      refusal: refusal("missing_argument", "asked", { missing: ["no_such.argument"], candidates: {} }),
    });
    expect(screen.getByTestId("operation-form-refusal-stray")).toHaveTextContent("no_such.argument");
  });
});

// The batch tray: "Add to batch" beside Preview.
describe("OperationForm: Add to batch", () => {
  it("is not offered without a handler", () => {
    renderForm("create_profile");
    expect(screen.queryByTestId("operation-form-add-to-batch")).toBeNull();
  });

  it("hands over the operation as typed, and does not preview it", async () => {
    const onAddToBatch = vi.fn();
    const { onSubmit, user } = renderForm("create_profile", { onAddToBatch });
    await user.type(control("pipeline_profile_id"), "profile_x");
    await user.click(screen.getByTestId("operation-form-add-to-batch"));
    expect(onAddToBatch).toHaveBeenCalledWith({
      op: "create_profile",
      args: { pipeline_profile_id: "profile_x" },
    });
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("makes the same checks as Preview: a missing required argument queues nothing", async () => {
    const onAddToBatch = vi.fn();
    const { user } = renderForm("create_profile", { onAddToBatch });
    await user.click(screen.getByTestId("operation-form-add-to-batch"));
    expect(onAddToBatch).not.toHaveBeenCalled();
    expect(screen.getByTestId("arg-error-pipeline_profile_id")).toHaveTextContent("required");
  });
});

describe("OperationForm without the helpers of a catalog", () => {
  it("renders with no references and no unused ids: pickers are text fields", async () => {
    const onSubmit = vi.fn();
    const user = userEvent.setup();
    render(<OperationForm entry={entryOf("create_product_link")} onSubmit={onSubmit} />);
    expect(control("pop_id")).not.toHaveAttribute("role", "combobox");
    await user.type(control("pop_id"), "pop_main");
    await user.type(control("product_id"), "prod_card");
    await user.click(screen.getByTestId("operation-form-submit"));
    expect(onSubmit).toHaveBeenCalledWith({
      op: "create_product_link",
      args: { pop_id: "pop_main", product_id: "prod_card" },
    });
  });
});
