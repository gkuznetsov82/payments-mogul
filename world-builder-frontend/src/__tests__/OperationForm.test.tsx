/* The generic operation form (spec 97 §Editor UI): one labeled input per
 * argument of the catalog entry, generated from its JSON Schema. The entries
 * are the service's own (captured catalog).
 */

import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import {
  OperationForm,
  argumentKind,
  isMoneySchema,
  skeletonFor,
} from "../components/OperationForm";
import type { CatalogEntry } from "../lib/editorTypes";
import { catalogEntry } from "./editorHarness";

function setup(entry: CatalogEntry, props: Partial<Parameters<typeof OperationForm>[0]> = {}) {
  const onSubmit = vi.fn();
  const user = userEvent.setup();
  render(<OperationForm entry={entry} onSubmit={onSubmit} {...props} />);
  return { onSubmit, user };
}

describe("OperationForm", () => {
  it("shows the summary, the required companions and the validation codes", () => {
    setup(catalogEntry("delete_product"));
    expect(screen.getByTestId("operation-form")).toHaveAttribute("data-op", "delete_product");
    expect(screen.getByTestId("operation-summary").textContent).toContain("Delete a product");
    expect(screen.getByTestId("operation-companions").textContent).toContain("rebind_map");
    const codes = screen.getByTestId("operation-codes").textContent ?? "";
    expect(codes).toContain("E_LINK_TARGET_MISSING");
    expect(codes).toContain("E_WORLD_MISSING_VENDOR");
  });

  it("renders one labeled input per argument and marks the required ones", () => {
    const entry = catalogEntry("create_product_link");
    setup(entry);
    for (const name of Object.keys(entry.arguments.properties)) {
      const input = screen.getByTestId(`arg-${name}`);
      // The label is tied to its input and names the argument.
      const label = document.querySelector(`label[for="${input.id}"]`);
      expect(label?.querySelector(".wb-field-name")?.textContent).toBe(name);
    }
    for (const name of entry.arguments.required) {
      expect(screen.getByTestId(`field-${name}`)).toHaveAttribute("data-required", "true");
    }
    expect(screen.getByTestId("field-known")).toHaveAttribute("data-required", "false");
  });

  it("maps each schema to its input kind", () => {
    const link = catalogEntry("create_product_link").arguments.properties;
    expect(argumentKind(link.pop_id)).toBe("string");
    expect(argumentKind(link.loads_per_month)).toBe("number");
    expect(argumentKind(link.onboarded_count)).toBe("integer");
    expect(argumentKind(link.known)).toBe("boolean");
    expect(argumentKind(link.opening_balance)).toBe("money");
    expect(isMoneySchema(link.opening_balance)).toBe(true);
    const del = catalogEntry("delete_product").arguments.properties;
    expect(argumentKind(del.on_reference)).toBe("enum");
    expect(argumentKind(del.rebind_map)).toBe("json");
    expect(argumentKind(catalogEntry("create_vendor").arguments.properties.product)).toBe("json");
  });

  it("submits a string, a number, an integer, a boolean and a money argument, and only what was set", async () => {
    const { onSubmit, user } = setup(catalogEntry("create_product_link"));
    await user.type(screen.getByTestId("arg-pop_id"), "pop_main");
    await user.type(screen.getByTestId("arg-product_id"), "prod_prepaid_alpha");
    await user.type(screen.getByTestId("arg-loads_per_month"), "2.5");
    await user.type(screen.getByTestId("arg-onboarded_count"), "40");
    await user.selectOptions(screen.getByTestId("arg-known"), "false");
    await user.type(screen.getByTestId("arg-load_target_amount"), "200");
    await user.click(screen.getByTestId("operation-form-submit"));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit).toHaveBeenCalledWith({
      op: "create_product_link",
      args: {
        pop_id: "pop_main",
        product_id: "prod_prepaid_alpha",
        loads_per_month: 2.5,
        onboarded_count: 40,
        known: false,
        load_target_amount: 200,
      },
    });
    // vendor_id, withdraws_per_month, opening_balance, ... were not set: not sent.
    const args = onSubmit.mock.calls[0][0].args;
    expect(args).not.toHaveProperty("vendor_id");
    expect(args).not.toHaveProperty("opening_balance");
  });

  it("writes a money argument as {amount, currency} when a currency is given", async () => {
    const { onSubmit, user } = setup(catalogEntry("create_product_link"), {
      initialValues: { pop_id: "pop_main", product_id: "prod_prepaid_alpha" },
    });
    await user.type(screen.getByTestId("arg-opening_balance"), "12.5");
    await user.type(screen.getByTestId("arg-opening_balance-currency"), "USD");
    await user.click(screen.getByTestId("operation-form-submit"));
    expect(onSubmit.mock.calls[0][0].args.opening_balance).toEqual({
      amount: 12.5,
      currency: "USD",
    });
  });

  it("refuses a currency without an amount", async () => {
    const { onSubmit, user } = setup(catalogEntry("create_product_link"), {
      initialValues: { pop_id: "pop_main", product_id: "prod_prepaid_alpha" },
    });
    await user.type(screen.getByTestId("arg-opening_balance-currency"), "USD");
    await user.click(screen.getByTestId("operation-form-submit"));
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByTestId("arg-error-opening_balance").textContent).toContain("amount");
  });

  it("submits an enum argument with the chosen value", async () => {
    const { onSubmit, user } = setup(catalogEntry("delete_product"));
    await user.type(screen.getByTestId("arg-product_id"), "prod_prepaid_alpha");
    const select = screen.getByTestId("arg-on_reference") as HTMLSelectElement;
    const labels = Array.from(select.options).map((o) => o.textContent);
    expect(labels).toEqual(["(not set)", "refuse", "rebind", "remove_dependents", "cascade"]);
    await user.selectOptions(select, screen.getByRole("option", { name: "remove_dependents" }));
    await user.click(screen.getByTestId("operation-form-submit"));
    expect(onSubmit).toHaveBeenCalledWith({
      op: "delete_product",
      args: { product_id: "prod_prepaid_alpha", on_reference: "remove_dependents" },
    });
  });

  it("parses an object argument from JSON and shows the parse error", async () => {
    const { onSubmit, user } = setup(catalogEntry("delete_product"), {
      initialValues: { product_id: "prod_prepaid_alpha", on_reference: "rebind" },
    });
    const map = screen.getByTestId("arg-rebind_map");
    fireEvent.change(map, { target: { value: '{"*": "prod_other"' } });
    await user.click(screen.getByTestId("operation-form-submit"));
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByTestId("arg-error-rebind_map").textContent).toContain("not valid JSON");

    fireEvent.change(map, { target: { value: '{"*": "prod_other"}' } });
    // Editing the field clears its error.
    expect(screen.queryByTestId("arg-error-rebind_map")).toBeNull();
    await user.click(screen.getByTestId("operation-form-submit"));
    expect(onSubmit).toHaveBeenCalledWith({
      op: "delete_product",
      args: {
        product_id: "prod_prepaid_alpha",
        on_reference: "rebind",
        rebind_map: { "*": "prod_other" },
      },
    });
  });

  it("does not submit while a required argument is missing, and says which", async () => {
    const { onSubmit, user } = setup(catalogEntry("create_product_link"));
    await user.type(screen.getByTestId("arg-pop_id"), "pop_main");
    await user.click(screen.getByTestId("operation-form-submit"));
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByTestId("arg-error-product_id")).toHaveTextContent("required");
    expect(screen.queryByTestId("arg-error-pop_id")).toBeNull();
  });

  it("refuses a fraction for an integer argument", async () => {
    const { onSubmit, user } = setup(catalogEntry("create_product_link"), {
      initialValues: { pop_id: "pop_main", product_id: "prod_prepaid_alpha" },
    });
    await user.type(screen.getByTestId("arg-onboarded_count"), "1.5");
    await user.click(screen.getByTestId("operation-form-submit"));
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByTestId("arg-error-onboarded_count")).toHaveTextContent("whole number");
  });

  it("starts from the initial values of every kind", async () => {
    const { onSubmit, user } = setup(catalogEntry("create_product_link"), {
      initialValues: {
        pop_id: "pop_main",
        product_id: "prod_prepaid_alpha",
        known: true,
        onboarded_count: 3,
        opening_balance: { amount: 5, currency: "USD" },
        load_target_amount: 120,
      },
    });
    expect(screen.getByTestId("arg-pop_id")).toHaveValue("pop_main");
    expect(screen.getByTestId("arg-known")).toHaveValue("true");
    expect(screen.getByTestId("arg-onboarded_count")).toHaveValue(3);
    expect(screen.getByTestId("arg-opening_balance")).toHaveValue(5);
    expect(screen.getByTestId("arg-opening_balance-currency")).toHaveValue("USD");
    await user.click(screen.getByTestId("operation-form-submit"));
    expect(onSubmit).toHaveBeenCalledWith({
      op: "create_product_link",
      args: {
        pop_id: "pop_main",
        product_id: "prod_prepaid_alpha",
        known: true,
        onboarded_count: 3,
        opening_balance: { amount: 5, currency: "USD" },
        load_target_amount: 120,
      },
    });
  });

  it("offers the ids of the draft and an unused id without applying either", async () => {
    const { onSubmit, user } = setup(catalogEntry("create_profile"), {
      knownValues: { pipeline_profile_id: ["prepaid_card_pipeline"] },
      suggestedIds: { pipeline_profile_id: "profile_1" },
    });
    const input = screen.getByTestId("arg-pipeline_profile_id") as HTMLInputElement;
    expect(input.value).toBe("");
    const listId = input.getAttribute("list")!;
    const options = document.querySelectorAll(`#${CSS.escape(listId)} option`);
    expect(Array.from(options).map((o) => o.getAttribute("value"))).toEqual([
      "prepaid_card_pipeline",
    ]);
    await user.click(screen.getByTestId("suggest-pipeline_profile_id"));
    expect(input.value).toBe("profile_1");
    await user.click(screen.getByTestId("operation-form-submit"));
    expect(onSubmit).toHaveBeenCalledWith({
      op: "create_profile",
      args: { pipeline_profile_id: "profile_1" },
    });
  });

  it("lists the keys of an object argument and fills in the required ones on request", async () => {
    const entry = catalogEntry("create_vendor");
    const { user } = setup(entry);
    expect(screen.getByTestId("arg-keys-product").textContent).toContain("product_class");
    await user.click(screen.getByTestId("template-product"));
    const typed = JSON.parse((screen.getByTestId("arg-product") as HTMLTextAreaElement).value);
    const required = entry.arguments.properties.product.required ?? [];
    expect(Object.keys(typed).sort()).toEqual([...required].sort());
    expect(skeletonFor({ type: "array", items: { type: "string" } })).toEqual([""]);
  });

  it("calls onCancel", async () => {
    const onCancel = vi.fn();
    const { user } = setup(catalogEntry("set_scenario"), { onCancel });
    await user.click(screen.getByTestId("operation-form-cancel"));
    expect(onCancel).toHaveBeenCalled();
  });
});

// The batch tray (orchestrator decision): "Add to batch" beside Preview.
describe("OperationForm: Add to batch", () => {
  it("is not offered without a handler", () => {
    setup(catalogEntry("create_profile"));
    expect(screen.queryByTestId("operation-form-add-to-batch")).toBeNull();
  });

  it("hands over the operation as typed, and does not preview it", async () => {
    const onAddToBatch = vi.fn();
    const { onSubmit, user } = setup(catalogEntry("create_profile"), { onAddToBatch });
    await user.type(screen.getByTestId("arg-pipeline_profile_id"), "profile_x");
    await user.click(screen.getByTestId("operation-form-add-to-batch"));
    expect(onAddToBatch).toHaveBeenCalledWith({
      op: "create_profile",
      args: { pipeline_profile_id: "profile_x" },
    });
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("makes the same checks as Preview: a missing required argument queues nothing", async () => {
    const onAddToBatch = vi.fn();
    const { user } = setup(catalogEntry("create_profile"), { onAddToBatch });
    await user.click(screen.getByTestId("operation-form-add-to-batch"));
    expect(onAddToBatch).not.toHaveBeenCalled();
    expect(screen.getByTestId("arg-error-pipeline_profile_id")).toHaveTextContent("required");
  });
});
