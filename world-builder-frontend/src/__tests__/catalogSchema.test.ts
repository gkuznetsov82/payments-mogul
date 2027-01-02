/* The reading of the catalog vocabulary (lib/catalogSchema.ts) against the
 * same cases as its reference, the Python of tests/test_wb_catalog_shapes.py
 * (`control_of`, `resolve`, `offered`, `is_empty`, `condition_holds`).
 */

import { describe, expect, it } from "vitest";

import {
  candidateText,
  choiceAlternatives,
  choiceLabel,
  choiceSubject,
  conditionHolds,
  conditionHoldsFor,
  controlOf,
  isEmptyValue,
  offered,
  pickerOptions,
  resolveSchema,
  scopesOf,
  suggestedIdFor,
  typedFieldsOf,
  valueOf,
  type SchemaFrame,
} from "../lib/catalogSchema";
import type { ArgumentSchema, RefMark, ReferenceIndex } from "../lib/editorTypes";
import { capturedReferences, entryOf } from "./formHarness";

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
};
const TEXT: ArgumentSchema = { anyOf: [{ type: "string" }, { type: "integer" }], "x-shape": "text" };
const GROUP: ArgumentSchema = {
  type: "object",
  properties: { a: { type: "string" } },
  additionalProperties: false,
};

describe("controlOf (catalog contract §1)", () => {
  it.each<[string, ArgumentSchema, string]>([
    ["the open shape", { type: "object", "x-open-shape": true }, "json"],
    ["money", MONEY, "money"],
    ["money forms without the mark", { anyOf: MONEY.anyOf }, "?"],
    ["a money mark on other forms", { anyOf: [{ type: "number" }, { type: "string" }], "x-shape": "money" }, "?"],
    ["text that may arrive as a number", TEXT, "text"],
    ["a string or an integer without the mark", { anyOf: TEXT.anyOf }, "?"],
    // The reference compares the two forms as a whole: a string, then an
    // integer, with nothing else on either (`_is_text`).
    ["a text mark on the forms the other way round", { anyOf: [{ type: "integer" }, { type: "string" }], "x-shape": "text" }, "?"],
    [
      "a text mark on forms that say more than their type",
      { anyOf: [{ type: "string", description: "x" }, { type: "integer" }], "x-shape": "text" },
      "?",
    ],
    ["a text mark on three forms", { anyOf: [{ type: "string" }, { type: "integer" }, { type: "number" }], "x-shape": "text" }, "?"],
    ["a reference", { type: "string", "x-ref": { kind: "vendor" } }, "picker"],
    ["an enum", { type: "string", enum: ["a", "b"] }, "select"],
    ["a reference with an enum is still a picker", { type: "string", enum: ["a"], "x-ref": { kind: "vendor" } }, "picker"],
    ["text", { type: "string" }, "text"],
    ["a new id", { type: "string", "x-new-id": "vendor" }, "text"],
    ["a number", { type: "number" }, "number"],
    ["a whole number", { type: "integer" }, "integer"],
    ["a boolean", { type: "boolean" }, "boolean"],
    ["a list of enum values", { type: "array", items: { type: "string", enum: ["a"] } }, "multi-select"],
    ["a list of text", { type: "array", items: { type: "string" } }, "rows"],
    ["a list of groups", { type: "array", items: GROUP }, "rows"],
    ["a bare array", { type: "array" }, "?"],
    ["an array of nothing", { type: "array", items: {} }, "?"],
    ["a group", GROUP, "group"],
    ["a closed object with no property", { type: "object", additionalProperties: false }, "?"],
    ["a bare object", { type: "object" }, "?"],
    ["an object with properties that is not closed", { type: "object", properties: { a: { type: "string" } } }, "?"],
    [
      "a map with authored keys",
      { type: "object", propertyNames: { type: "string" }, additionalProperties: { type: "string" } },
      "map",
    ],
    ["a map without the key schema", { type: "object", additionalProperties: { type: "string" } }, "?"],
    ["a map of nothing", { type: "object", propertyNames: { type: "string" }, additionalProperties: {} }, "?"],
    ["a union of types", { type: ["string", "null"] }, "?"],
    ["no type", { description: "x" }, "?"],
  ])("%s", (_what, schema, control) => {
    expect(controlOf(schema)).toBe(control);
  });

  it("reads the captured catalog as the reference does", () => {
    const vendor = entryOf("create_vendor").arguments.properties;
    expect(controlOf(vendor.vendor_id)).toBe("text");
    expect(controlOf(vendor.region_id)).toBe("picker");
    expect(controlOf(vendor.product)).toBe("group");
    const product = vendor.product.properties!;
    expect(controlOf(product.product_class)).toBe("select");
    expect(controlOf(product.pipeline_profile_id)).toBe("picker");
    expect(controlOf(product.entity_roles)).toBe("map");
    expect(controlOf(product.entity_roles.additionalProperties as ArgumentSchema)).toBe("group");
    expect(controlOf(product.coding_table)).toBe("map");
    expect(controlOf(product.coding_table.properties!.default)).toBe("group");
    expect(controlOf(product.coding_table.properties!.default.properties!.mcc)).toBe("text");
    expect(controlOf(product.accepted_instrument_classes)).toBe("multi-select");
    expect(controlOf(product.served_needs)).toBe("rows");
    const pop = entryOf("create_pop").arguments.properties;
    expect(controlOf(pop.own_funds)).toBe("group");
    expect(controlOf(pop.own_funds.properties!.opening_amount)).toBe("money");
    expect(controlOf(pop.spending_needs)).toBe("rows");
    expect(controlOf(entryOf("add_fee").arguments.properties.filter)).toBe("json");
  });
});

describe("resolveSchema (catalog contract §3.1)", () => {
  const outer: SchemaFrame = {
    pipeline_profile_id: { type: "string", description: "outer" },
    channel: { type: "object", properties: { message_pattern: { type: "string", enum: ["a"] } } },
  };
  const product: SchemaFrame = { pipeline_profile_id: { type: "string", description: "inner" } };
  const row: SchemaFrame = { container_ref: { type: "string" } };

  it("looks a name up in the object that holds the field, then outward", () => {
    expect(resolveSchema([outer, row], "pipeline_profile_id")?.description).toBe("outer");
    expect(resolveSchema([outer, product, row], "pipeline_profile_id")?.description).toBe("inner");
    expect(resolveSchema([outer, row], "container_ref")).toBe(row.container_ref);
    expect(resolveSchema([outer, row], "no_such")).toBeNull();
  });

  it("descends a dotted name from the argument it starts with", () => {
    expect(resolveSchema([outer, row], "channel.message_pattern")?.enum).toEqual(["a"]);
    expect(resolveSchema([outer, row], "channel.no_such")).toBeNull();
    expect(resolveSchema([outer], "pipeline_profile_id.deeper")).toBeNull();
  });

  it("finds the profile of a container row as the reference example says", () => {
    const product_ = entryOf("create_product").arguments.properties;
    const item = product_.value_container_balances.items!.properties!;
    expect(item.container_ref["x-ref"]?.profile).toBe("pipeline_profile_id");
    expect(resolveSchema([product_, item], "pipeline_profile_id")).toBe(product_.pipeline_profile_id);
    const vendor = entryOf("create_vendor").arguments.properties;
    const inProduct = vendor.product.properties!;
    expect(
      resolveSchema([vendor, inProduct, inProduct.value_container_balances.items!.properties!], "pipeline_profile_id"),
    ).toBe(inProduct.pipeline_profile_id);
  });
});

describe("offered (catalog contract §3.2)", () => {
  const index: ReferenceIndex = {
    product: [
      { id: "p1", label: "One", vendor: "v1", product_class: "SinkProduct" },
      { id: "p2", label: "Two", vendor: "v2", product_class: "CustodianProduct" },
      { id: "p3", label: "Three", vendor: "v2", product_class: "SinkProduct" },
    ],
    container: [
      { id: "c1", label: "c1", profile: "q", product: ["p1", "p3"], context_scoped: false },
      { id: "c2", label: "c2", profile: "q", product: ["p1", "p3"], context_scoped: true },
      { id: "c3", label: "c3", profile: "r", product: ["p2"], context_scoped: false },
      { id: "c1", label: "c1 again", profile: "r", product: ["p2"], context_scoped: false },
    ],
    role: [
      { id: "self", label: "self", product: "p1", profile: "q" },
      { id: "bank", label: "bank", product: "p2", profile: "r" },
    ],
    context_role: [
      { id: "ctx.instrument", label: "ctx.instrument" },
      { id: "ctx.pop", label: "ctx.pop" },
    ],
  };

  it("starts from the entries of the kind, each id once", () => {
    expect(offered(index, { kind: "product" })).toEqual(["p1", "p2", "p3"]);
    expect(offered(index, { kind: "container" })).toEqual(["c1", "c2", "c3"]);
    expect(offered(index, { kind: "no_such_kind" })).toEqual([]);
    expect(offered(null, { kind: "product" })).toEqual([]);
  });

  it("keeps the product classes the argument accepts", () => {
    expect(offered(index, { kind: "product", classes: ["CustodianProduct"] })).toEqual(["p2"]);
    expect(offered(index, { kind: "product", classes: ["SinkProduct"] })).toEqual(["p1", "p3"]);
  });

  it("keeps the entries whose field equals `where`", () => {
    expect(offered(index, { kind: "container", where: { context_scoped: false } })).toEqual(["c1", "c3"]);
    expect(offered(index, { kind: "container", where: { context_scoped: true } })).toEqual(["c2"]);
  });

  it("narrows by the value of each scope; an empty value does not filter", () => {
    const mark: RefMark = { kind: "product", vendor: "vendor_id" };
    expect(scopesOf(mark)).toEqual({ vendor: "vendor_id" });
    expect(offered(index, mark, {})).toEqual(["p1", "p2", "p3"]);
    expect(offered(index, mark, { vendor: "" })).toEqual(["p1", "p2", "p3"]);
    expect(offered(index, mark, { vendor: "v2" })).toEqual(["p2", "p3"]);
    expect(offered(index, mark, { vendor: "nobody" })).toEqual([]);
  });

  it("matches a scope against a list field by membership; an entry without the field is dropped", () => {
    const mark: RefMark = { kind: "container", product: "product_id", profile: "pipeline_profile_id" };
    expect(offered(index, mark, { product: "p3" })).toEqual(["c1", "c2"]);
    expect(offered(index, mark, { product: "p2" })).toEqual(["c3", "c1"]);
    expect(offered(index, mark, { product: "p2", profile: "q" })).toEqual([]);
    expect(offered(index, { kind: "product", profile: "pipeline_profile_id" }, { profile: "q" })).toEqual([]);
  });

  it("adds the context references, then the literal tokens", () => {
    const mark: RefMark = { kind: "role", context: true, also: ["load_payer"], profile: "pipeline_profile_id" };
    expect(offered(index, mark, { profile: "q" })).toEqual(["self", "ctx.instrument", "ctx.pop", "load_payer"]);
    expect(offered(index, { kind: "role" })).toEqual(["self", "bank"]);
  });

  it("on a mark with keys_of offers the typed keys, and no entry while a scope has no value", () => {
    const mark: RefMark = { kind: "role", keys_of: "entity_roles", product: "product_id" };
    expect(scopesOf(mark)).toEqual({ product: "product_id" });
    expect(offered(index, mark, {}, ["mine"])).toEqual(["mine"]);
    expect(offered(index, mark, { product: "new_product" }, ["mine", "other"])).toEqual(["mine", "other"]);
    expect(offered(index, mark, { product: "p1" }, ["self", "mine"])).toEqual(["self", "mine"]);
    // Typed keys are for `keys_of` alone.
    expect(offered(index, { kind: "role" }, {}, ["mine"])).toEqual(["self", "bank"]);
    // Without a scope key there is nothing to wait for.
    expect(offered(index, { kind: "role", keys_of: "entity_roles" }, {}, ["mine"])).toEqual(["self", "bank", "mine"]);
  });

  it("offers on the captured index what each scope of the catalog selects", () => {
    const references = capturedReferences();
    const classOf = (id: string) => references.product.find((p) => p.id === id)?.product_class;
    const custodian = entryOf("bind_pop_custodian").arguments.properties.custodian_product.properties!.product_id["x-ref"]!;
    const custodians = offered(references, custodian);
    expect(custodians.length).toBeGreaterThan(0);
    expect(custodians).toEqual(
      references.product.filter((p) => p.product_class === "CustodianProduct").map((p) => p.id),
    );
    const channel = offered(references, entryOf("create_channel_link").arguments.properties.product_id["x-ref"]!);
    expect(channel.length).toBeGreaterThan(0);
    for (const id of channel) expect(classOf(id)).toBe("SinkChannelProduct");

    // The vendor argument narrows a product picker.
    const anyProduct = entryOf("rename_product").arguments.properties.product_id["x-ref"]!;
    expect(offered(references, anyProduct)).toEqual(references.product.map((p) => p.id));
    const owner = references.product[0].vendor as string;
    expect(offered(references, anyProduct, { vendor: owner })).toEqual(
      references.product.filter((p) => p.vendor === owner).map((p) => p.id),
    );

    // A container of a product is one of the profile the product binds, and
    // an opening is not on a per-holder container.
    const instrument = references.product.find((p) => p.instrument === true)!;
    const opening = entryOf("set_container_opening").arguments.properties.container_ref["x-ref"]!;
    const containers = offered(references, opening, { product: instrument.id });
    expect(containers.length).toBeGreaterThan(0);
    for (const id of containers) {
      const entry = references.container.find((c) => c.id === id && (c.product as string[]).includes(instrument.id))!;
      expect(entry.context_scoped).toBe(false);
      expect(entry.profile).toBe(instrument.profile);
    }

    // A role of a rule is one a product that runs the profile binds, or a
    // context reference, or the contract token.
    const party = offered(references, entryOf("set_demand_parties").arguments.properties.debtor_role["x-ref"]!, {
      profile: instrument.profile,
    });
    const bound = references.role.filter((r) => r.product === instrument.id).map((r) => r.id);
    for (const role of bound) expect(party).toContain(role);
    expect(party).toEqual(expect.arrayContaining(["ctx.pop", "ctx.instrument", "load_payer"]));

    // A claim is one its holder declares.
    const claim = entryOf("set_deposit_opening").arguments.properties.claim_ref["x-ref"]!;
    const pop = references.pop[0].id;
    expect(offered(references, claim, { holder: pop })).toEqual(
      references.claim.filter((c) => c.holder === pop).map((c) => c.id),
    );
  });

  it("shows each option with what tells it apart", () => {
    const options = pickerOptions(index, { kind: "product", classes: ["SinkProduct"], context: false }, { vendor: "v2" });
    expect(options.map((o) => o.id)).toEqual(["p1", "p3"]);
    expect(options[0]).toMatchObject({ label: "One", detail: "v1 · SinkProduct" });
    const withTokens = pickerOptions(index, { kind: "role", context: true, also: ["load_payer"], keys_of: "m" }, {}, ["typed"]);
    expect(withTokens.map((o) => [o.id, o.detail])).toEqual([
      ["self", "p1 · q"],
      ["bank", "p2 · r"],
      ["ctx.instrument", "context reference"],
      ["ctx.pop", "context reference"],
      ["load_payer", "contract token"],
      ["typed", "typed in this form"],
    ]);
    expect(withTokens.find((o) => o.id === "typed")?.entry).toBeNull();
  });
});

// ADR-0012 decision 38 / spec 97 §Companion fixes: "The issuer-profile picker
// offers profiles that post on `customer_funds`. The funding-rail picker
// offers products whose profile declares `Load`. The custodian-role picker
// offers `CustodianProduct`. The author may still type an id the picker does
// not offer." The entries carry the three fields; the marks name them in
// `where`. The index is written by hand: no id of a shipped world.
describe("the narrowed pickers (decision 38): `where` on the fields of the entries", () => {
  const index: ReferenceIndex = {
    profile: [
      { id: "card_issuing", label: "card_issuing", vendor: ["v_cards"], product: ["card"], posts_customer_funds: true },
      { id: "acquiring", label: "acquiring", vendor: ["v_acq"], product: ["acq"], posts_customer_funds: false },
      { id: "rail", label: "rail", vendor: ["v_rail"], product: ["topup"], posts_customer_funds: false },
      // An entry without the field is not one that posts.
      { id: "bare", label: "bare", vendor: [], product: [] },
    ],
    product: [
      { id: "card", label: "Card", vendor: "v_cards", product_class: "RetailPayment-Card-Prepaid", profile: "card_issuing", declares_load: false },
      { id: "topup", label: "Top-up rail", vendor: "v_rail", product_class: "SinkProduct", profile: "rail", declares_load: true },
      { id: "acq", label: "Acquiring", vendor: "v_acq", product_class: "SinkProduct", profile: "acquiring", declares_load: false },
      { id: "accounts", label: "Accounts", vendor: "v_bank", product_class: "CustodianProduct", profile: "banking", declares_load: true },
    ],
    role: [
      { id: "bank_role", label: "bank_role (accounts)", vendor: "v_cards", product: "card", profile: "card_issuing", selector: { product_id: "accounts" }, resolves_to_class: "CustodianProduct" },
      { id: "rail_role", label: "rail_role (topup)", vendor: "v_cards", product: "card", profile: "card_issuing", selector: { product_id: "topup" }, resolves_to_class: "SinkProduct" },
      { id: "self", label: "self (v_cards)", vendor: "v_cards", product: "card", profile: "card_issuing", selector: { agent_id: "v_cards" }, resolves_to_class: null },
      // The same role name on another product, where it names no custodian.
      { id: "bank_role", label: "bank_role (acq)", vendor: "v_rail", product: "topup", profile: "rail", selector: { product_id: "acq" }, resolves_to_class: "SinkProduct" },
      { id: "keeper", label: "keeper (accounts)", vendor: "v_rail", product: "topup", profile: "rail", selector: { product_id: "accounts" }, resolves_to_class: "CustodianProduct" },
    ],
    context_role: [{ id: "ctx.pop", label: "ctx.pop" }],
  };
  const custodian = { resolves_to_class: "CustodianProduct" };

  it("the issuer-profile picker omits a profile that does not post on customer_funds", () => {
    const mark: RefMark = { kind: "profile", where: { posts_customer_funds: true } };
    expect(offered(index, mark)).toEqual(["card_issuing"]);
    expect(pickerOptions(index, mark).map((o) => o.id)).toEqual(["card_issuing"]);
    // Without the mark the picker offers every profile.
    expect(offered(index, { kind: "profile" })).toEqual(["card_issuing", "acquiring", "rail", "bare"]);
  });

  it("the funding-rail picker omits a product whose profile does not declare Load, with its vendor scope and its classes as before", () => {
    const mark: RefMark = { kind: "product", vendor: "vendor_id", where: { declares_load: true } };
    expect(offered(index, mark)).toEqual(["topup", "accounts"]);
    expect(offered(index, mark, { vendor: "v_rail" })).toEqual(["topup"]);
    expect(offered(index, mark, { vendor: "v_cards" })).toEqual([]);
    expect(offered(index, { ...mark, classes: ["SinkProduct"] })).toEqual(["topup"]);
  });

  it("the custodian-role picker offers only the roles that resolve to a CustodianProduct", () => {
    // Of one product (a claim of an existing product), of one profile (a
    // claim end of a rule), and of the whole draft while neither is given.
    const ofProduct: RefMark = { kind: "role", product: "product_id", where: custodian };
    expect(offered(index, ofProduct, { product: "card" })).toEqual(["bank_role"]);
    expect(offered(index, ofProduct, { product: "topup" })).toEqual(["keeper"]);
    expect(offered(index, ofProduct)).toEqual(["bank_role", "keeper"]);
    const ofProfile: RefMark = { kind: "role", profile: "pipeline_profile_id", where: custodian };
    expect(offered(index, ofProfile, { profile: "rail" })).toEqual(["keeper"]);
    // A role that names no product by product_id resolves to no class.
    expect(offered(index, { kind: "role", where: { resolves_to_class: null } })).toEqual(["self"]);
    // The entry shown for a shared role name is the one that resolves to a custodian.
    expect(pickerOptions(index, ofProduct)[0].entry?.product).toBe("card");
    // A context reference or a token the mark asks for is not an entry: it stays.
    expect(offered(index, { ...ofProduct, context: true, also: ["load_payer"] }, { product: "card" })).toEqual([
      "bank_role",
      "ctx.pop",
      "load_payer",
    ]);
  });

  describe("a role typed in the same form (`keys_of`)", () => {
    // The product is new: no role of the draft is its own, and the picker
    // offers the keys typed in the map of role selectors.
    const mark: RefMark = { kind: "role", keys_of: "entity_roles", product: "product_id", where: custodian };
    const typed = {
      to_bank: { product_id: "accounts" },
      to_bank_of: { product_id: "accounts", agent_id: "v_bank" },
      to_rail: { product_id: "topup" },
      to_vendor: { agent_id: "v_bank" },
      to_sink: { local: true },
      to_new: { product_id: "made_in_this_batch" },
      wrong_vendor: { product_id: "accounts", agent_id: "v_rail" },
    };
    const keys = [...Object.keys(typed), "nothing_yet"];

    it("reads what the selector typed under each key resolves to", () => {
      expect(typedFieldsOf(index, mark, typed)).toEqual({
        to_bank: { resolves_to_class: "CustodianProduct" },
        to_bank_of: { resolves_to_class: "CustodianProduct" },
        to_rail: { resolves_to_class: "SinkProduct" },
        // No product named by product_id: no class.
        to_vendor: { resolves_to_class: null },
        to_sink: { resolves_to_class: null },
        // A product the draft does not have, or not under that vendor: not known.
        to_new: {},
        wrong_vendor: {},
      });
      // Only a role is read off a selector.
      expect(typedFieldsOf(index, { kind: "container", keys_of: "containers" }, typed)).toEqual({});
      expect(typedFieldsOf(null, mark, { to_bank: { product_id: "accounts" } })).toEqual({ to_bank: {} });
    });

    it("leaves out a typed role the form shows to be no custodian, and keeps what it cannot tell", () => {
      const fields = typedFieldsOf(index, mark, typed);
      const values = { product: "new_card" };
      expect(offered(index, mark, values, keys, fields)).toEqual([
        "to_bank",
        "to_bank_of",
        "to_new",
        "wrong_vendor",
        "nothing_yet",
      ]);
      expect(pickerOptions(index, mark, values, keys, fields).map((o) => [o.id, o.detail])).toEqual([
        ["to_bank", "typed in this form"],
        ["to_bank_of", "typed in this form"],
        ["to_new", "typed in this form"],
        ["wrong_vendor", "typed in this form"],
        ["nothing_yet", "typed in this form"],
      ]);
    });

    it("a mark without `where` offers every typed key, whatever it resolves to", () => {
      const plain: RefMark = { kind: "role", keys_of: "entity_roles", product: "product_id" };
      const fields = typedFieldsOf(index, plain, typed);
      expect(offered(index, plain, { product: "new_card" }, keys, fields)).toEqual(keys);
      // And without the fields the keys are offered as the reference reading offers them.
      expect(offered(index, mark, { product: "new_card" }, keys)).toEqual(keys);
    });
  });
});

describe("conditions (catalog contract §0.2, §6)", () => {
  const properties: SchemaFrame = { kind: {}, flag: {}, other: {}, none: {}, group: { properties: { inner: {} } } };
  const holds = (condition: unknown, values: Record<string, unknown> = {}) =>
    conditionHolds(condition, [[properties, values]]);

  it("empty is not given, empty text, or a list, group or map with no value in it", () => {
    for (const empty of [undefined, null, "", [], {}, { a: null }, { a: { b: "" } }, [null, ""]]) {
      expect(isEmptyValue(empty), JSON.stringify(empty)).toBe(true);
    }
    for (const value of [0, false, "x", [0], { a: false }, { a: { b: "x" } }]) {
      expect(isEmptyValue(value), JSON.stringify(value)).toBe(false);
    }
  });

  it("true asks for any value, false for none, a list for one of its values", () => {
    expect(holds({ other: true }, { other: "x" })).toBe(true);
    expect(holds({ other: true }, { other: 0 })).toBe(true);
    expect(holds({ other: true }, { other: false })).toBe(true);
    for (const empty of [undefined, null, "", [], {}, { a: null }, { a: { b: "" } }, [null, ""]]) {
      expect(holds({ other: true }, { other: empty })).toBe(false);
      expect(holds({ other: false }, { other: empty })).toBe(true);
    }
    expect(holds({ kind: ["a", "b"] }, { kind: "b" })).toBe(true);
    expect(holds({ kind: ["a"] }, { kind: "b" })).toBe(false);
    expect(holds({ kind: ["a"] })).toBe(false);
    expect(holds({ flag: [true] }, { flag: true })).toBe(true);
    expect(holds({ flag: [true] })).toBe(false);
    expect(holds({ kind: ["a"], other: true }, { kind: "a", other: "x" })).toBe(true);
    expect(holds({ kind: ["a"], other: true }, { kind: "a" })).toBe(false);
    expect(holds(true)).toBe(true);
  });

  it("is one rule, whatever the values are read from", () => {
    const read = (values: Record<string, unknown>) => (name: string) => values[name];
    // The bare `true` always holds; anything that is no condition does not.
    expect(conditionHoldsFor(true, read({}))).toBe(true);
    for (const none of [false, null, undefined, "x", 1, ["a"]]) {
      expect(conditionHoldsFor(none, read({ a: "x" })), JSON.stringify(none)).toBe(false);
    }
    expect(conditionHoldsFor({ a: ["x"], b: true, c: false }, read({ a: "x", b: 0 }))).toBe(true);
    expect(conditionHoldsFor({ a: ["x"], b: true }, read({ a: "x" }))).toBe(false);
    expect(conditionHoldsFor({ a: "x" }, read({ a: "x" }))).toBe(false);
    // conditionHolds is that rule over the enclosing objects.
    for (const [condition, values] of [
      [true, {}],
      [{ kind: ["a"] }, { kind: "a" }],
      [{ kind: ["a"] }, { kind: "b" }],
      [{ other: false }, { other: [] }],
      [{ other: 3 }, { other: 3 }],
    ] as [unknown, Record<string, unknown>][]) {
      expect(holds(condition, values)).toBe(conditionHoldsFor(condition, read(values)));
    }
  });

  it("looks the names up like every annotation: innermost object first, dotted names descend", () => {
    expect(holds({ "group.inner": true }, { group: { inner: 1 } })).toBe(true);
    expect(holds({ "group.inner": true }, { group: {} })).toBe(false);
    const inner: [SchemaFrame, Record<string, unknown>] = [{ kind: {} }, { kind: "a" }];
    expect(conditionHolds({ kind: ["a"], other: true }, [[properties, { kind: "b", other: 1 }], inner])).toBe(true);
    expect(valueOf([[properties, { kind: "b" }], inner], "kind")).toBe("a");
    expect(valueOf([[properties, { kind: "b" }], inner], "nowhere")).toBeUndefined();
  });
});

describe("what the controls say", () => {
  it("offers the unused id of a kind, and another one for each id the form already holds", () => {
    const ids = { vendor_id: "vendor_1", product_id: "prod_1", pop_id: "pop_1", pipeline_profile_id: "profile_1" };
    expect(suggestedIdFor("vendor", ids)).toBe("vendor_1");
    expect(suggestedIdFor("profile", ids)).toBe("profile_1");
    expect(suggestedIdFor("fee", ids)).toBeNull();
    expect(suggestedIdFor(undefined, ids)).toBeNull();
    expect(suggestedIdFor("vendor", null)).toBeNull();
    expect(suggestedIdFor("vendor", ids, new Set(["vendor_1"]))).toBe("vendor_2");
    expect(suggestedIdFor("vendor", ids, new Set(["vendor_1", "vendor_2", "vendor_3"]))).toBe("vendor_4");
    expect(suggestedIdFor("vendor", { vendor_id: "acme" }, new Set(["acme"]))).toBe("acme_2");
  });

  it("names a choice by its alternatives, and a role selector as a selector kind", () => {
    const choice = { required: true, options: [{ label: "bind", keys: ["a"] }, { label: "remove", keys: ["b"] }] };
    expect(choiceLabel("", choice)).toBe("bind / remove");
    expect(choiceLabel("source", choice)).toBe("source: bind / remove");
    expect(choiceLabel("selector", choice, "role_selector")).toBe("selector selector kind");
  });

  it("tells two choices with the same alternatives apart by what the keys of each share", () => {
    const side = (prefix: string) => ({
      required: true,
      options: [
        { label: "container", keys: [`${prefix}_container_ref`] },
        { label: "claim", keys: [`${prefix}_claim`] },
      ],
    });
    const address = {
      required: true,
      options: [{ label: "by trigger", keys: ["trigger_id"], with: ["occurrence"] }, { label: "by position", keys: ["index"] }],
    };
    const all = [address, side("source"), side("destination")];
    expect(all.map((choice) => choiceSubject(choice, all))).toEqual(["", "source", "destination"]);
    expect(choiceAlternatives(all[1], "source")).toBe("source: container / claim");
    expect(choiceAlternatives(all[0])).toBe("by trigger / by position");
    expect(choiceLabel("", all[2], undefined, "destination")).toBe("destination: container / claim");
    expect(choiceLabel("rule", all[1], undefined, "source")).toBe("rule: source: container / claim");
    // A choice alone needs no subject, and the whole words of the keys count.
    expect(choiceSubject(all[1], [all[1]])).toBe("");
    const pair = (first: string, second: string) => ({
      required: false,
      options: [{ label: "x", keys: [first] }, { label: "y", keys: [second] }],
    });
    const settle = pair("settlement_claim_ref", "settlement_cash");
    const fee = pair("fee_claim_ref", "fee_cash");
    expect(choiceSubject(settle, [settle, fee])).toBe("settlement");
    // Keys that share nothing: the position of the choice.
    const one = pair("a", "b");
    const two = pair("c", "d");
    expect([one, two].map((choice) => choiceSubject(choice, [one, two]))).toEqual(["choice 1", "choice 2"]);
    // In the captured catalog the two sides of a transfer are told apart.
    const transfer = entryOf("add_asset_transfer").arguments["x-choice"] ?? [];
    expect(transfer.map((choice) => choiceSubject(choice, transfer))).toEqual(["source", "destination"]);
  });

  it("shows a candidate as an id or as a role selector", () => {
    expect(candidateText("Purchase")).toBe("Purchase");
    expect(candidateText({ product_id: "p1" })).toBe("product p1");
    expect(candidateText({ product_id: "p1", agent_id: "v1" })).toBe("product p1, vendor v1");
    expect(candidateText({ agent_id: "v1" })).toBe("vendor v1");
    expect(candidateText({ local: true })).toBe("local sink");
    expect(candidateText(7)).toBe("7");
  });
});
