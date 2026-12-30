/* Typing, picking and naming in the generated forms (spec 97 §Editor UI):
 *
 *   - "A map with authored keys ... is a set of key and value rows": a key
 *     that begins with the name of a fixed key can be typed;
 *   - a reference argument "offers the matching entries of the draft": a
 *     product picker is not narrowed by the vendor its own pick filled in;
 *   - "An object is a labeled group of fields": no two controls of one form
 *     share an accessible name;
 *   - the unused id a form offers is not one the queued batch already uses.
 */

import { cleanup, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { ArgumentSchema } from "../lib/editorTypes";
import {
  allEntries,
  capturedReferences,
  control,
  entryOf,
  entryWith,
  offeredBy,
  openEverything,
  pick,
  renderForm,
} from "./formHarness";

const references = capturedReferences();

describe("a map with a fixed key: typing an authored key", () => {
  // The coding table of a channel, as the catalog publishes it: authored
  // category keys beside the fixed key `default`.
  const table = () => entryWith({ coding_table: entryOf("kit_channel").arguments.properties.coding_table });
  const coding = () => screen.getByRole("group", { name: "coding_table" });
  const rows = () => coding().querySelectorAll('[data-testid^="map-row-coding_table-"]');

  it("a key that begins with the fixed key's name is typed in one go: the row, its values and the focus stay", async () => {
    expect(Object.keys(table().arguments.properties.coding_table.properties ?? {})).toEqual(["default"]);
    const { user, submit } = renderForm(table());
    await user.click(screen.getByRole("button", { name: "Add a key to coding_table" }));
    // The author gives the values of the row first.
    await user.type(within(rows()[0] as HTMLElement).getByLabelText(/\.mcc$/), "5812");
    await user.type(within(rows()[0] as HTMLElement).getByLabelText(/\.threeds_rate$/), "0.3");
    const key = screen.getByLabelText("coding_table key 1");
    // Key by key: the text reads "default" on the way.
    await user.type(key, "default");
    expect(rows()).toHaveLength(1);
    expect(key).toHaveFocus();
    expect(key).toHaveValue("default");
    // The fixed row has taken nothing while the key is being typed.
    expect(control("coding_table.default.mcc")).toHaveValue("");
    await user.type(key, "_dining");
    expect(rows()).toHaveLength(1);
    expect(screen.getByLabelText("coding_table key 1")).toBe(key);
    expect(key).toHaveFocus();
    expect(key).toHaveValue("default_dining");
    expect(control("coding_table.default_dining.mcc")).toHaveValue("5812");
    expect(control("coding_table.default_dining.threeds_rate")).toHaveValue(0.3);
    expect(control("coding_table.default.mcc")).toHaveValue("");
    expect(control("coding_table.default.threeds_rate")).toHaveValue(null);

    // What is sent holds the authored key with its own values.
    await user.type(control("coding_table.default.mcc"), "5999");
    await user.type(control("coding_table.default.threeds_rate"), "0");
    const call = await submit();
    expect(call?.args.coding_table).toEqual({
      default: { mcc: "5999", threeds_rate: 0 },
      default_dining: { mcc: "5812", threeds_rate: 0.3 },
    });
  });

  it("a row whose key is left as exactly the fixed key's name becomes the fixed row, and the focus follows", async () => {
    const { user } = renderForm(table());
    await user.click(screen.getByRole("button", { name: "Add a key to coding_table" }));
    await user.type(within(rows()[0] as HTMLElement).getByLabelText(/\.mcc$/), "5812");
    const key = screen.getByLabelText("coding_table key 1");
    await user.type(key, "default");
    expect(rows()).toHaveLength(1);
    // Leaving the key input for the value of the same row.
    await user.tab();
    expect(rows()).toHaveLength(0);
    expect(control("coding_table.default.mcc")).toHaveValue("5812");
    expect(control("coding_table.default.mcc")).toHaveFocus();
  });

  it("the same holds for a fixed key that is there by a condition", async () => {
    // `funding_rail_product` is a fixed key of entity_roles for a product
    // that keeps balances; a role named after it with a suffix is its own row.
    const roles: ArgumentSchema = {
      type: "object",
      propertyNames: { type: "string" },
      additionalProperties: { type: "string" },
      properties: { rail: { type: "string", "x-when": { kind: ["card"] } } },
    };
    const { user, submit } = renderForm(entryWith({ kind: { type: "string" }, roles }));
    await user.type(control("kind"), "card");
    await user.click(screen.getByRole("button", { name: "Add a key to roles" }));
    const key = screen.getByLabelText("roles key 1");
    await user.type(key, "rail_2");
    expect(key).toHaveFocus();
    expect(key).toHaveValue("rail_2");
    await user.type(control("roles.rail_2"), "x");
    expect((await submit())?.args).toEqual({ kind: "card", roles: { rail_2: "x" } });
  });
});

describe("a product picker with its vendor part", () => {
  const all = references.product.map((p) => p.id);

  it("still offers every product after one was picked: the vendor the pick filled in does not narrow it", async () => {
    const { user } = renderForm("set_role_binding");
    expect(all.length).toBeGreaterThan(2);
    expect(await offeredBy(user, "product_id")).toEqual(all);
    const first = references.product[0];
    const other = references.product[1];
    expect(other.vendor).not.toBe(first.vendor);
    await pick(user, "product_id", first.id);
    expect(control("vendor_id")).toHaveValue(first.vendor as string);
    // Opened again: the whole list, not only the picked vendor's products.
    expect(await offeredBy(user, "product_id")).toEqual(all);
    // Another product is chosen from the list, and its vendor follows.
    await pick(user, "product_id", other.id);
    expect(control("product_id")).toHaveValue(other.id);
    expect(control("vendor_id")).toHaveValue(other.vendor as string);
    expect(await offeredBy(user, "product_id")).toEqual(all);
  });

  it("a vendor chosen first narrows the list, and a product of another vendor typed over it keeps it narrowed", async () => {
    const { user } = renderForm("set_role_binding");
    const first = references.product[0];
    const mine = references.product.filter((p) => p.vendor === first.vendor).map((p) => p.id);
    await user.type(control("vendor_id"), first.vendor as string);
    await user.keyboard("{Escape}");
    expect(await offeredBy(user, "product_id")).toEqual(mine);
    // A product id that is not that vendor's is not "its own vendor": the
    // vendor still says something, and the list stays the vendor's.
    await user.type(control("product_id"), "prod_somewhere_else");
    await user.keyboard("{Escape}");
    expect(await offeredBy(user, "product_id")).toEqual(mine);
  });

  it("holds for a picker that offers some classes only", async () => {
    const { user } = renderForm("create_product_link");
    const before = await offeredBy(user, "product_id");
    expect(before.length).toBeGreaterThan(1);
    await pick(user, "product_id", before[0]);
    expect(await offeredBy(user, "product_id")).toEqual(before);
  });
});

describe("accessible names inside one form", () => {
  it("two choices with the same alternatives say what each is about", async () => {
    const { user, submit } = renderForm("add_asset_transfer");
    const source = screen.getByLabelText("source: container / claim");
    const destination = screen.getByLabelText("destination: container / claim");
    expect(source).not.toBe(destination);
    expect(source.tagName).toBe("SELECT");
    expect(screen.queryByLabelText("container / claim")).toBeNull();
    // The visible label says it too.
    expect(source.closest('[data-testid^="choice-"]')).toHaveTextContent("source: container / claim");
    expect(destination.closest('[data-testid^="choice-"]')).toHaveAttribute("data-subject", "destination");
    // And what is marked required and not given names each side once.
    const warnings = screen.getAllByTestId("form-warning").map((el) => el.textContent);
    expect(warnings).toContain("source: choose one of: container, claim");
    expect(warnings).toContain("destination: choose one of: container, claim");
    expect(new Set(warnings).size).toBe(warnings.length);
    // The selectors still do what they did.
    await user.selectOptions(source, "container");
    await user.selectOptions(destination, "claim");
    expect(control("source_container_ref")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "destination_claim" })).toBeInTheDocument();
    expect(await submit()).toBeNull();
  });

  it("a choice whose alternatives no other choice repeats keeps its plain name", () => {
    renderForm("update_asset_transfer");
    expect(screen.getByLabelText("by trigger / by position").tagName).toBe("SELECT");
    expect(screen.getByLabelText("source: container / claim")).toBeInTheDocument();
  });

  it("an option of a multi-select is named by its field and its value, not by another field's name", async () => {
    const { user, submit } = renderForm("update_settlement_demand");
    // `netting` is the argument; `clear: netting` the option that clears it.
    const netting = screen.getByLabelText("netting");
    expect(netting.tagName).toBe("SELECT");
    const option = screen.getByLabelText("clear: netting") as HTMLInputElement;
    expect(option.type).toBe("checkbox");
    expect(option).toHaveAttribute("data-testid", "arg-clear-option-netting");
    // What is shown is the value; the field's name is there for the name only.
    expect(option.closest("label")?.querySelector(".wb-sr-only")).toHaveTextContent("clear:");
    await user.click(option);
    await user.type(control("pipeline_profile_id"), "p");
    await user.keyboard("{Escape}");
    await user.type(control("settlement_demand_id"), "d");
    await user.keyboard("{Escape}");
    expect((await submit())?.args.clear).toEqual(["netting"]);
  });

  it("no form of the catalog has two controls with one accessible name", () => {
    const clashes: string[] = [];
    for (const entry of allEntries()) {
      renderForm(entry);
      // Every optional group added, a row in every list and map.
      openEverything();
      const form = screen.getByTestId("operation-form");
      const seen = new Map<string, number>();
      for (const el of form.querySelectorAll<HTMLElement>("input, select, textarea")) {
        const label = el.closest("label");
        const name = el.getAttribute("aria-label") ?? label?.textContent?.trim() ?? "";
        expect(name, `${entry.name}: a control without a name`).not.toBe("");
        seen.set(name, (seen.get(name) ?? 0) + 1);
      }
      for (const [name, count] of seen) if (count > 1) clashes.push(`${entry.name}: '${name}' x${count}`);
      // One form at a time.
      cleanup();
    }
    expect(clashes).toEqual([]);
  });
});

describe("the unused id a form offers", () => {
  it("is none of the ids the queued batch already names", async () => {
    const reserved = new Set(["vendor_1", "prod_1", "prod_2", "profile_1"]);
    const { user } = renderForm("kit_funding_rail", { reserved });
    expect(screen.getByTestId("suggest-vendor_id")).toHaveTextContent("unused id: vendor_2");
    expect(screen.getByTestId("suggest-product_id")).toHaveTextContent("unused id: prod_3");
    expect(screen.getByTestId("suggest-pipeline_profile_id")).toHaveTextContent("unused id: profile_2");
    await user.click(screen.getByTestId("suggest-vendor_id"));
    await waitFor(() => expect(control("vendor_id")).toHaveValue("vendor_2"));
  });

  it("is the catalog's own suggestion when nothing is queued", () => {
    renderForm("kit_funding_rail");
    expect(screen.getByTestId("suggest-vendor_id")).toHaveTextContent("unused id: vendor_1");
  });
});
