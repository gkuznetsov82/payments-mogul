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

import type { ArgumentSchema, ReferenceIndex } from "../lib/editorTypes";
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
    expect(control("coding_table.default_dining.threeds_rate")).toHaveValue("0.3");
    expect(control("coding_table.default.mcc")).toHaveValue("");
    expect(control("coding_table.default.threeds_rate")).toHaveValue("");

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

// ADR-0012 decision 38 / spec 97 §Companion fixes: "The issuer-profile picker
// offers profiles that post on `customer_funds`. The funding-rail picker
// offers products whose profile declares `Load`. The custodian-role picker
// offers `CustodianProduct`. The author may still type an id the picker does
// not offer." The marks and the entries are written by hand in the shapes the
// service publishes (`x-ref ... where`, and `posts_customer_funds`,
// `declares_load`, `resolves_to_class` on the entries); no id is one of a
// shipped world.
describe("the narrowed pickers (decision 38)", () => {
  const draft: ReferenceIndex = {
    vendor: [
      { id: "v_cards", label: "Cards" },
      { id: "v_rail", label: "Rail" },
      { id: "v_acq", label: "Acquirer" },
      { id: "v_bank", label: "Bank" },
    ],
    profile: [
      { id: "card_issuing", label: "card_issuing", vendor: ["v_cards"], product: ["card"], posts_customer_funds: true },
      { id: "acquiring", label: "acquiring", vendor: ["v_acq"], product: ["acq"], posts_customer_funds: false },
      { id: "rail", label: "rail", vendor: ["v_rail"], product: ["topup"], posts_customer_funds: false },
      { id: "banking", label: "banking", vendor: ["v_bank"], product: ["accounts"], posts_customer_funds: false },
    ],
    product: [
      { id: "card", label: "Card", vendor: "v_cards", product_class: "RetailPayment-Card-Prepaid", profile: "card_issuing", declares_load: false },
      { id: "topup", label: "Top-up rail", vendor: "v_rail", product_class: "SinkProduct", profile: "rail", declares_load: true },
      { id: "acq", label: "Acquiring", vendor: "v_acq", product_class: "SinkProduct", profile: "acquiring", declares_load: false },
      { id: "accounts", label: "Accounts", vendor: "v_bank", product_class: "CustodianProduct", profile: "banking", declares_load: false },
    ],
    role: [
      { id: "bank_role", label: "bank_role (accounts)", vendor: "v_cards", product: "card", profile: "card_issuing", selector: { product_id: "accounts" }, resolves_to_class: "CustodianProduct" },
      { id: "rail_role", label: "rail_role (topup)", vendor: "v_cards", product: "card", profile: "card_issuing", selector: { product_id: "topup" }, resolves_to_class: "SinkProduct" },
      { id: "self", label: "self (v_cards)", vendor: "v_cards", product: "card", profile: "card_issuing", selector: { agent_id: "v_cards" }, resolves_to_class: null },
      { id: "issuer_role", label: "issuer_role (card)", vendor: "v_rail", product: "topup", profile: "rail", selector: { product_id: "card" }, resolves_to_class: "RetailPayment-Card-Prepaid" },
      { id: "keeper", label: "keeper (accounts)", vendor: "v_rail", product: "topup", profile: "rail", selector: { product_id: "accounts" }, resolves_to_class: "CustodianProduct" },
    ],
    context_role: [{ id: "ctx.pop", label: "ctx.pop" }],
  };
  const text = (more: Partial<ArgumentSchema> = {}): ArgumentSchema => ({ type: "string", ...more });
  const closed = (properties: Record<string, ArgumentSchema>, more: Partial<ArgumentSchema> = {}): ArgumentSchema => ({
    type: "object",
    properties,
    additionalProperties: false,
    ...more,
  });
  const CUSTODIAN = { resolves_to_class: "CustodianProduct" };
  /** The role selector of the catalog, with `where` on the `x-ref` of its
   *  `product_id` part (contract: that is where a role selector carries it). */
  function selectorWhere(where: Record<string, unknown>): ArgumentSchema {
    const selector = entryOf("set_role_binding").arguments.properties.selector;
    expect(selector["x-shape"]).toBe("role_selector");
    const part = selector.properties!.product_id;
    expect(part["x-ref"]?.kind).toBe("product");
    part["x-ref"] = { ...part["x-ref"]!, where };
    return selector;
  }
  const unlisted = (path: string) => screen.queryByTestId(`unlisted-${path}`);

  it("the issuer-profile picker omits a profile that does not post on customer_funds; a typed id is kept and sent", async () => {
    const entry = entryWith({
      instrument_profile_id: text({ "x-ref": { kind: "profile", where: { posts_customer_funds: true } } }),
      any_profile_id: text({ "x-ref": { kind: "profile" } }),
    });
    const { user, submit } = renderForm(entry, { references: draft });
    // The same draft, without the mark: every profile.
    expect(await offeredBy(user, "any_profile_id")).toEqual(["card_issuing", "acquiring", "rail", "banking"]);
    expect(await offeredBy(user, "instrument_profile_id")).toEqual(["card_issuing"]);

    // An id the picker does not offer is typed all the same.
    await user.type(control("instrument_profile_id"), "acquiring");
    await user.keyboard("{Escape}");
    expect(control("instrument_profile_id")).toHaveValue("acquiring");
    expect(control("instrument_profile_id")).toHaveAttribute("data-listed", "false");
    expect(unlisted("instrument_profile_id")).toHaveTextContent("sent as typed");
    expect((await submit())?.args).toEqual({ instrument_profile_id: "acquiring" });

    // An offered one is picked from the list.
    await user.clear(control("instrument_profile_id"));
    await pick(user, "instrument_profile_id", "card_issuing");
    expect(control("instrument_profile_id")).toHaveAttribute("data-listed", "true");
    expect((await submit())?.args).toEqual({ instrument_profile_id: "card_issuing" });
  });

  it("the funding-rail picker omits a product whose profile does not declare Load, before and after a pick fills its vendor", async () => {
    // A product with its optional vendor part, as a kit takes an existing party.
    const entry = entryWith({
      funding_rail_product: closed(
        {
          vendor_id: text({ "x-ref": { kind: "vendor", of: "product_id" } }),
          product_id: text({ "x-ref": { kind: "product", vendor: "vendor_id", where: { declares_load: true } } }),
        },
        { required: ["product_id"] },
      ),
    }, { required: ["funding_rail_product"] });
    const { user, submit } = renderForm(entry, { references: draft });
    expect(await offeredBy(user, "funding_rail_product.product_id")).toEqual(["topup"]);
    await pick(user, "funding_rail_product.product_id", "topup");
    expect(control("funding_rail_product.vendor_id")).toHaveValue("v_rail");
    expect(await offeredBy(user, "funding_rail_product.product_id")).toEqual(["topup"]);
    expect((await submit())?.args).toEqual({ funding_rail_product: { product_id: "topup", vendor_id: "v_rail" } });

    // A product that declares no Load is not offered; typed, it is kept and sent.
    await user.clear(control("funding_rail_product.product_id"));
    await user.type(control("funding_rail_product.product_id"), "card");
    await user.keyboard("{Escape}");
    expect(unlisted("funding_rail_product.product_id")).toHaveTextContent("sent as typed");
    expect((await submit())?.args.funding_rail_product).toMatchObject({ product_id: "card" });
  });

  it("a role selector applies `where` on its product part, as an argument and as the value of a fixed key of a map", async () => {
    const selector = selectorWhere({ declares_load: true });
    const entry = entryWith({
      selector,
      entity_roles: {
        type: "object",
        propertyNames: text({ "x-new-id": "role" }),
        additionalProperties: selectorWhere({}),
        properties: { funding_rail_product: selectorWhere({ declares_load: true }), plain_product: selectorWhere({}) },
      },
    }, { required: ["selector"] });
    const { user, submit } = renderForm(entry, { references: draft });

    await user.selectOptions(screen.getByLabelText("selector selector kind"), "product");
    expect(await offeredBy(user, "selector.product_id")).toEqual(["topup"]);
    // The vendor a product selector may carry is not narrowed by the mark of the product.
    expect(await offeredBy(user, "selector.agent_id")).toEqual(["v_cards", "v_rail", "v_acq", "v_bank"]);

    await user.selectOptions(screen.getByLabelText("entity_roles.funding_rail_product selector kind"), "product");
    expect(await offeredBy(user, "entity_roles.funding_rail_product.product_id")).toEqual(["topup"]);
    // Another role of the same map, whose selector carries no `where`: every product.
    await user.selectOptions(screen.getByLabelText("entity_roles.plain_product selector kind"), "product");
    expect(await offeredBy(user, "entity_roles.plain_product.product_id")).toEqual(["card", "topup", "acq", "accounts"]);

    await pick(user, "entity_roles.funding_rail_product.product_id", "topup");
    // What the picker does not offer is typed, kept and sent.
    await user.type(control("selector.product_id"), "acq");
    await user.keyboard("{Escape}");
    expect(unlisted("selector.product_id")).toHaveTextContent("sent as typed");
    expect((await submit())?.args).toEqual({
      selector: { product_id: "acq" },
      entity_roles: { funding_rail_product: { product_id: "topup" } },
    });
  });

  it("the custodian-role picker of an existing product offers only the roles that resolve to a CustodianProduct", async () => {
    const entry = entryWith({
      product_id: text({ "x-ref": { kind: "product" } }),
      custodian_role: text({ "x-ref": { kind: "role", product: "product_id", where: CUSTODIAN } }),
      any_role: text({ "x-ref": { kind: "role", product: "product_id" } }),
    });
    const { user, submit } = renderForm(entry, { references: draft });
    // With no product given yet: the custodian roles of the whole draft.
    expect(await offeredBy(user, "custodian_role")).toEqual(["bank_role", "keeper"]);
    await pick(user, "product_id", "card");
    expect(await offeredBy(user, "any_role")).toEqual(["bank_role", "rail_role", "self"]);
    expect(await offeredBy(user, "custodian_role")).toEqual(["bank_role"]);
    await pick(user, "custodian_role", "bank_role");
    expect((await submit())?.args).toEqual({ product_id: "card", custodian_role: "bank_role" });

    // A role bound to another class is not offered; typed, it is kept and sent.
    await user.clear(control("custodian_role"));
    await user.type(control("custodian_role"), "rail_role");
    await user.keyboard("{Escape}");
    expect(control("custodian_role")).toHaveAttribute("data-listed", "false");
    expect(unlisted("custodian_role")).toHaveTextContent("sent as typed");
    expect((await submit())?.args).toEqual({ product_id: "card", custodian_role: "rail_role" });
  });

  it("holds inside a claim end of a rule, where the role is one of the profile", async () => {
    const entry = entryWith({
      pipeline_profile_id: text({ "x-ref": { kind: "profile" } }),
      source_claim: closed({
        custodian_role: text({ "x-ref": { kind: "role", profile: "pipeline_profile_id", where: CUSTODIAN } }),
        claim_ref: text(),
      }),
    });
    const { user, submit } = renderForm(entry, { references: draft });
    await pick(user, "pipeline_profile_id", "rail");
    await user.click(screen.getByTestId("group-add-source_claim"));
    // Of the roles the products of the rail profile bind (issuer_role, keeper), the custodian one.
    expect(await offeredBy(user, "source_claim.custodian_role")).toEqual(["keeper"]);
    await user.type(control("source_claim.custodian_role"), "issuer_role");
    await user.keyboard("{Escape}");
    await user.type(control("source_claim.claim_ref"), "float");
    expect((await submit())?.args).toEqual({
      pipeline_profile_id: "rail",
      source_claim: { custodian_role: "issuer_role", claim_ref: "float" },
    });
  });

  it("for a product the call creates, a role typed in the form is offered unless its selector names another class", async () => {
    const mark = { kind: "role", keys_of: "entity_roles", product: "product_id" };
    const entry = entryWith({
      product_id: text({ "x-new-id": "product" }),
      entity_roles: {
        type: "object",
        propertyNames: text({ "x-new-id": "role" }),
        additionalProperties: selectorWhere({}),
      },
      default_product_role: text({ "x-ref": mark }),
      claims: {
        type: "array",
        items: closed(
          { claim_ref: text(), custodian_role: text({ "x-ref": { ...mark, where: CUSTODIAN } }) },
          { required: ["claim_ref", "custodian_role"] },
        ),
      },
    });
    const { user, submit } = renderForm(entry, {
      references: draft,
      initialValues: {
        product_id: "new_card",
        entity_roles: {
          to_bank: { product_id: "accounts" },
          to_rail: { product_id: "topup" },
          to_vendor: { agent_id: "v_bank" },
          to_new: { product_id: "made_in_this_batch" },
        },
      },
    });
    await user.click(screen.getByRole("button", { name: "Add a row to claims" }));
    // A picker of the same keys without the mark offers them all.
    expect(await offeredBy(user, "default_product_role")).toEqual(["to_bank", "to_rail", "to_vendor", "to_new"]);
    // The custodian role: the role typed to the bank, and the one whose
    // product this draft does not have yet. Not the rail, not a bare vendor.
    expect(await offeredBy(user, "claims.0.custodian_role")).toEqual(["to_bank", "to_new"]);

    // Pointing the typed role at the bank makes it one.
    const rail = control("entity_roles.to_rail.product_id");
    await user.clear(rail);
    await pick(user, "entity_roles.to_rail.product_id", "accounts");
    expect(await offeredBy(user, "claims.0.custodian_role")).toEqual(["to_bank", "to_rail", "to_new"]);

    // A role the picker leaves out is typed, kept and sent.
    await user.type(control("claims.0.claim_ref"), "float");
    await user.type(control("claims.0.custodian_role"), "to_vendor");
    await user.keyboard("{Escape}");
    expect(unlisted("claims.0.custodian_role")).toHaveTextContent("sent as typed");
    expect((await submit())?.args.claims).toEqual([{ claim_ref: "float", custodian_role: "to_vendor" }]);
  });
});
