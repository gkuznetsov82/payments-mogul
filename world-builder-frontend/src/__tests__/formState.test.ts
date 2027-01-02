/* What a generated form holds and how it becomes arguments
 * (lib/formState.ts): the lookup rule of the annotations, what is sent and
 * what is not, what stops a submit and what is only named, and writing at a
 * path for the candidates of a refusal.
 */

import { describe, expect, it } from "vitest";

import type { ArgumentSchema, ChoiceMark, ConditionMark } from "../lib/editorTypes";
import { conditionHolds } from "../lib/catalogSchema";
import {
  emptyGroup,
  groupFrame,
  groupFromValue,
  hintRequired,
  holds,
  isActive,
  lookup,
  mapFrame,
  mapRows,
  pathExists,
  readForm,
  revealPaths,
  scopeValues,
  setAtPath,
  typedKeyValues,
  typedKeys,
  vendorPairs,
  type GroupState,
  type ObjectSchema,
  type RuntimeFrame,
} from "../lib/formState";
import { entryOf } from "./formHarness";

const text = (description = "x"): ArgumentSchema => ({ type: "string", description });
const group = (properties: Record<string, ArgumentSchema>, more: Partial<ArgumentSchema> = {}): ArgumentSchema => ({
  type: "object",
  additionalProperties: false,
  properties,
  ...more,
});

/** The frames a field inside `path` of the form sees, outermost first. */
function framesAt(schema: ObjectSchema, state: GroupState, path: string[] = []): RuntimeFrame[] {
  const frames = [groupFrame(schema, state)];
  let currentSchema: ObjectSchema = schema;
  let currentState = state;
  for (const key of path) {
    currentSchema = currentSchema.properties![key];
    currentState = currentState.fields[key] as GroupState;
    frames.push(groupFrame(currentSchema, currentState));
  }
  return frames;
}

describe("the lookup rule (catalog contract §3.1)", () => {
  const schema: ObjectSchema = {
    properties: {
      pipeline_profile_id: text(),
      channel: group({ message_pattern: { type: "string", enum: ["single", "dual"] } }),
      product: group({
        pipeline_profile_id: text(),
        row: group({ container_ref: text() }),
      }),
      plain: group({ container_ref: text() }),
    },
  };
  const state = groupFromValue(
    schema,
    {
      pipeline_profile_id: "outer",
      channel: { message_pattern: "dual" },
      product: { pipeline_profile_id: "inner", row: { container_ref: "c" } },
      plain: { container_ref: "d" },
    },
    true,
  );

  it("reads a name in the object that holds the field, then in each enclosing object", () => {
    expect(lookup(framesAt(schema, state, ["plain"]), "pipeline_profile_id")).toBe("outer");
    expect(lookup(framesAt(schema, state, ["product", "row"]), "pipeline_profile_id")).toBe("inner");
    expect(lookup(framesAt(schema, state, ["product", "row"]), "container_ref")).toBe("c");
    expect(lookup(framesAt(schema, state, ["product", "row"]), "no_such")).toBeUndefined();
  });

  it("descends a dotted name from the argument it starts with", () => {
    expect(lookup(framesAt(schema, state, ["product", "row"]), "channel.message_pattern")).toBe("dual");
    expect(lookup(framesAt(schema, state), "product.row.container_ref")).toBe("c");
    expect(lookup(framesAt(schema, state), "channel.no_such")).toBeUndefined();
  });

  it("gives the scopes of a reference the values they name", () => {
    const mark = { kind: "container", profile: "pipeline_profile_id", vendor: "vendor_id", where: {} };
    expect(scopeValues(mark, framesAt(schema, state, ["product", "row"]))).toEqual({ profile: "inner" });
    expect(scopeValues(mark, framesAt(schema, state, ["plain"]))).toEqual({ profile: "outer" });
  });

  it("an argument that is not shown has no value: hidden by a condition, an unchosen alternative, a group not added", () => {
    const conditional: ObjectSchema = {
      properties: {
        kind: { type: "string", enum: ["a", "b"] },
        pattern: { type: "string", enum: ["dual"], "x-when": { kind: ["a"] } },
        delay: { type: "integer", "x-when": { pattern: ["dual"] } },
        fee: group({ payer: text() }),
        container: text(),
        claim: text(),
      },
      "x-choice": [
        { required: false, options: [{ label: "container", keys: ["container"] }, { label: "claim", keys: ["claim"] }] },
      ],
    };
    const typed = groupFromValue(conditional, { kind: "b", pattern: "dual", container: "vault" }, true);
    // `pattern` was typed while kind was "a"; kind is "b" now.
    expect(lookup([groupFrame(conditional, typed)], "pattern")).toBeUndefined();
    expect(isActive([groupFrame(conditional, typed)], "delay")).toBe(false);
    expect(lookup([groupFrame(conditional, typed)], "container")).toBe("vault");
    expect(lookup([groupFrame(conditional, typed)], "claim")).toBeUndefined();
    expect(isActive([groupFrame(conditional, typed)], "claim")).toBe(false);
    // A group that is not added holds nothing; added and empty, still nothing.
    expect(lookup([groupFrame(conditional, typed)], "fee")).toBeUndefined();
    expect(holds({ fee: true }, [groupFrame(conditional, typed)])).toBe(false);
    const added = setAtPath(conditional, typed, "fee.payer", "ctx.pop");
    expect(holds({ fee: true }, [groupFrame(conditional, added)])).toBe(true);
    expect(holds({ fee: false }, [groupFrame(conditional, typed)])).toBe(true);
  });

  it("answers conditions that name each other, or their own group, without going round", () => {
    const circular: ObjectSchema = {
      properties: {
        a: { type: "string", "x-when": { b: true } },
        b: { type: "string", "x-when": { a: true } },
        fee: group({
          payer: { type: "string", "x-when": { fee: true } },
          share: { type: "number", "x-when": { fee: true }, "x-required": { fee: true } },
        }),
      },
    };
    const state_ = groupFromValue(circular, { a: "x", b: "y", fee: { payer: "p", share: 1 } }, true);
    const started = Date.now();
    expect(readForm(circular, state_).args).toEqual({ fee: {} });
    expect(Date.now() - started).toBeLessThan(500);
  });

  it("x-required marks a field while its condition holds", () => {
    const pop = entryOf("create_pop").arguments;
    const own = pop.properties.own_funds;
    const share = own.properties!.cash_share;
    const unbanked = groupFromValue(pop, { own_funds: { opening_amount: 1 } }, true);
    expect(hintRequired(share, framesAt(pop, unbanked, ["own_funds"]))).toBe(false);
    const banked = groupFromValue(pop, { own_funds: { custodian_product: { product_id: "bank" } } }, true);
    expect(hintRequired(share, framesAt(pop, banked, ["own_funds"]))).toBe(true);
  });

  it("finds the vendor part of a product reference, and the keys typed in a map", () => {
    const link = entryOf("create_channel_link").arguments.properties;
    expect(vendorPairs(link)).toEqual({ product_id: "vendor_id" });
    expect(vendorPairs(entryOf("create_profile").arguments.properties)).toEqual({});

    const product = entryOf("create_product").arguments;
    const mark = product.properties.default_product_role["x-ref"]!;
    expect(mark.keys_of).toBe("entity_roles");
    const none = emptyGroup(product, true);
    expect(typedKeys(mark, [groupFrame(product, none)])).toEqual([]);
    const some = groupFromValue(
      product,
      { entity_roles: { self_product: { product_id: "p" }, bank: { product_id: "b" } } },
      true,
    );
    expect(typedKeys(mark, [groupFrame(product, some)])).toEqual(["self_product", "bank"]);
  });

  it("gives the value typed under each key of that map: the selector a typed role names", () => {
    const product = entryOf("create_product").arguments;
    const mark = product.properties.default_product_role["x-ref"]!;
    expect(typedKeyValues(mark, [groupFrame(product, emptyGroup(product, true))])).toEqual({});
    const some = groupFromValue(
      product,
      {
        entity_roles: {
          // A fixed key of the map and two authored ones.
          correspondent_product: { product_id: "b", agent_id: "v" },
          self_product: { product_id: "p" },
          sink: { local: true },
        },
      },
      true,
    );
    const frames = [groupFrame(product, some)];
    expect(typedKeyValues(mark, frames)).toEqual({
      correspondent_product: { product_id: "b", agent_id: "v" },
      self_product: { product_id: "p" },
      sink: { local: true },
    });
    expect(typedKeys(mark, frames)).toEqual(["correspondent_product", "self_product", "sink"]);
    // Read from inside a row of the claims, where the custodian role is picked.
    const claimRow = product.properties.claims.items!;
    const inner = [...frames, groupFrame(claimRow, emptyGroup(claimRow, true))];
    expect(Object.keys(typedKeyValues(claimRow.properties!.custodian_role["x-ref"]!, inner))).toEqual([
      "correspondent_product",
      "self_product",
      "sink",
    ]);
    // A mark that names no map has nothing typed.
    expect(typedKeyValues({ kind: "role" }, frames)).toEqual({});
  });
});

describe("what is sent", () => {
  const choice: ChoiceMark = {
    required: true,
    options: [
      { label: "vendor", keys: ["agent_id"] },
      { label: "product", keys: ["product_id"], with: ["agent_id"] },
      { label: "local sink", keys: ["local"] },
    ],
  };
  const selector = group(
    { agent_id: text(), product_id: text(), local: { type: "boolean" } },
    { "x-choice": [choice], "x-shape": "role_selector" },
  );

  it("starts on the alternative a value holds: a product with its vendor is the product alternative", () => {
    const schema: ObjectSchema = { properties: { selector } };
    const read = (value: unknown) => readForm(schema, groupFromValue(schema, { selector: value }, true)).args;
    expect(read({ agent_id: "v" })).toEqual({ selector: { agent_id: "v" } });
    expect(read({ product_id: "p", agent_id: "v" })).toEqual({ selector: { product_id: "p", agent_id: "v" } });
    expect(read({ local: true })).toEqual({ selector: { local: true } });
    // `false` for a flag is the same as leaving it out: no alternative is chosen.
    const none = readForm(schema, groupFromValue(schema, { selector: { local: false } }, true));
    expect(none.args).toEqual({ selector: {} });
    expect(none.report.warnings).toEqual([
      { path: "selector", kind: "choice", text: "choose one of: vendor, product, local sink" },
    ]);
  });

  it("only `required` and unreadable text stop a submit; every annotation is a warning", () => {
    const schema: ObjectSchema = {
      required: ["id"],
      properties: {
        id: text(),
        count: { type: "integer" },
        fact: { type: "number", "x-money-fact": { amount: "Custodian cash", required: "always" } },
        hinted: { type: "string", "x-required": true },
        a: { type: "number" },
        b: { type: "number" },
      },
      "x-any-of": [{ keys: ["a", "b"], text: "give a or b" }],
    };
    const empty = readForm(schema, emptyGroup(schema, true));
    expect(empty.report.errors).toEqual({ id: "required" });
    expect(empty.report.warnings).toEqual([
      { path: "fact", kind: "money-fact", text: "Custodian cash" },
      { path: "hinted", kind: "required", text: "required here" },
      { path: "", kind: "any-of", text: "give a or b" },
    ]);
    const bad = readForm(schema, groupFromValue(schema, { id: "x", count: "1.5", fact: 0, hinted: "h", b: 0 }, true));
    expect(bad.report.errors).toEqual({ count: "not a whole number" });
    expect(bad.report.warnings).toEqual([]);
    const good = readForm(schema, groupFromValue(schema, { id: "x", count: 2, fact: 0, hinted: "h", b: 0 }, true));
    expect(good.report).toEqual({ errors: {}, warnings: [] });
    expect(good.args).toEqual({ id: "x", count: 2, fact: 0, hinted: "h", b: 0 });
  });

  it("round-trips the arguments of a call at every depth", () => {
    const pop = entryOf("create_pop").arguments;
    const args = {
      pop_id: "pop_x",
      pop_label: "X",
      pop_count: 10,
      daily_onboard: 0.1,
      daily_active: 0.5,
      daily_transact_amount: { amount: 20, currency: "USD" },
      refund_to_purchase_ratio: 0,
      own_funds: { opening_amount: 100, daily_income: 0, custodian_product: { product_id: "b" }, cash_share: 0.25 },
      spending_needs: [{ geography: "domestic", category: "g", presence: "in_person", share: 1, avg_ticket: 12 }],
      channel_links: [{ product_id: "c", known: false, spend_share: 0.5 }],
    };
    const { args: read, report } = readForm(pop, groupFromValue(pop, args, true));
    expect(report).toEqual({ errors: {}, warnings: [] });
    expect(read).toEqual(args);

    const vendor = entryOf("create_vendor").arguments;
    const product = {
      vendor_id: "v",
      vendor_label: "V",
      product: {
        product_id: "p",
        product_label: "P",
        product_class: "SinkChannelProduct",
        pipeline_profile_id: "q",
        entity_roles: { self_agent: { agent_id: "v" }, sink: { local: true } },
        accepted_instrument_classes: ["RetailPayment-Card-Prepaid"],
        message_pattern: "single_message",
        served_needs: [{ geography: "domestic", category: "g", presence: "e_com" }],
        coding_table: { default: { mcc: "5411", threeds_rate: 0 }, g: { mcc: "5999", threeds_rate: 0.5 } },
      },
    };
    expect(readForm(vendor, groupFromValue(vendor, product, true)).args).toEqual(product);
    // An integer mcc read from a document is sent back as text.
    const numeric = JSON.parse(JSON.stringify(product));
    numeric.product.coding_table.default.mcc = 5411;
    expect(readForm(vendor, groupFromValue(vendor, numeric, true)).args).toEqual(product);
  });
});

describe("writing at a path (the candidates of a refusal)", () => {
  const selector = group(
    { agent_id: text(), product_id: text() },
    {
      "x-choice": [
        {
          required: true,
          options: [
            { label: "vendor", keys: ["agent_id"] },
            { label: "product", keys: ["product_id"], with: ["agent_id"] },
          ],
        },
      ],
    },
  );
  const schema: ObjectSchema = {
    properties: {
      spend_intent_id: text(),
      instrument_intents: group({ spend: text(), refund: text() }),
      instrument_roles: {
        type: "object",
        propertyNames: text(),
        additionalProperties: selector,
      },
      rows: { type: "array", items: group({ id: text() }) },
      scheme: group({ names: group({ demand_id: text() }) }),
    },
  };

  it("knows which paths the schema has", () => {
    for (const path of [
      "spend_intent_id",
      "instrument_intents.spend",
      "instrument_roles.any_role",
      "instrument_roles.any_role.product_id",
      "rows.0.id",
      "scheme.names.demand_id",
    ]) {
      expect(pathExists(schema, path), path).toBe(true);
    }
    for (const path of ["no_such", "instrument_intents.no_such", "spend_intent_id.deeper"]) {
      expect(pathExists(schema, path), path).toBe(false);
    }
  });

  it("reveals a field: its groups are added, and the map gets a row for a key it lacks", () => {
    const start = emptyGroup(schema, true);
    expect(readForm(schema, start).args).toEqual({});
    const shown = revealPaths(schema, start, [
      "instrument_intents.refund",
      "instrument_roles.processor",
      "scheme.names.demand_id",
      "no_such.path",
    ]);
    expect((shown.fields.instrument_intents as GroupState).present).toBe(true);
    expect(((shown.fields.scheme as GroupState).fields.names as GroupState).present).toBe(true);
    const roles = shown.fields.instrument_roles;
    expect(roles.kind === "map" && roles.rows.map((r) => (r.key.kind === "text" ? r.key.text : ""))).toEqual([
      "processor",
    ]);
    // Revealing again adds nothing.
    const again = revealPaths(schema, shown, ["instrument_roles.processor"]);
    expect(again.fields.instrument_roles.kind === "map" && again.fields.instrument_roles.rows).toHaveLength(1);
    // Nothing was typed yet.
    expect(readForm(schema, shown).args).toEqual({
      instrument_intents: {},
      instrument_roles: { processor: {} },
      scheme: { names: {} },
    });
  });

  it("sets a candidate: an id, or a role selector under its key", () => {
    let state = emptyGroup(schema, true);
    state = setAtPath(schema, state, "spend_intent_id", "Purchase");
    state = setAtPath(schema, state, "instrument_intents.refund", "Refund");
    state = setAtPath(schema, state, "instrument_roles.processor", { product_id: "p", agent_id: "v" });
    state = setAtPath(schema, state, "instrument_roles.scheme", { agent_id: "s" });
    state = setAtPath(schema, state, "rows.0.id", "first");
    expect(readForm(schema, state)).toEqual({
      args: {
        spend_intent_id: "Purchase",
        instrument_intents: { refund: "Refund" },
        instrument_roles: { processor: { product_id: "p", agent_id: "v" }, scheme: { agent_id: "s" } },
        rows: [{ id: "first" }],
      },
      report: { errors: {}, warnings: [] },
    });
    // Another candidate for the same key replaces the first.
    state = setAtPath(schema, state, "instrument_roles.processor", { agent_id: "other" });
    expect(readForm(schema, state).args.instrument_roles).toEqual({
      processor: { agent_id: "other" },
      scheme: { agent_id: "s" },
    });
  });
});

describe("a bare true as a condition (catalog contract §0.2)", () => {
  it("holds for what is typed as it does for plain values", () => {
    const schema: ObjectSchema = { properties: { kind: text(), extra: { ...text(), "x-when": true } } };
    const state = groupFromValue(schema, { kind: "k", extra: "e" }, true);
    const frames = framesAt(schema, state);
    expect(holds(true, frames)).toBe(true);
    expect(conditionHolds(true, [])).toBe(true);
    // The two readings agree on a mapping, on nothing and on a non-condition.
    const conditions: ConditionMark[] = [{ kind: ["k"] }, { kind: ["x"] }, { kind: true }, { kind: false }, {}];
    for (const condition of conditions) {
      expect(holds(condition, frames), JSON.stringify(condition)).toBe(
        conditionHolds(condition, [[schema.properties ?? {}, { kind: "k", extra: "e" }]]),
      );
    }
    expect(holds(false, frames)).toBe(false);
  });

  it("a field shown by `x-when: true` is shown and sent", () => {
    const schema: ObjectSchema = { properties: { kind: text(), extra: { ...text(), "x-when": true } } };
    const state = groupFromValue(schema, { kind: "k", extra: "e" }, true);
    expect(isActive(framesAt(schema, state), "extra")).toBe(true);
    expect(readForm(schema, state).args).toEqual({ kind: "k", extra: "e" });
  });

  it("an `x-any-of` entry with `when: true` applies", () => {
    const schema: ObjectSchema = {
      properties: { a: text(), b: text() },
      "x-any-of": [{ keys: ["a", "b"], text: "one of them", when: true }],
    };
    const none = readForm(schema, emptyGroup(schema, true));
    expect(none.report.warnings).toEqual([{ path: "", kind: "any-of", text: "one of them" }]);
    expect(readForm(schema, groupFromValue(schema, { b: "x" }, true)).report.warnings).toEqual([]);
  });
});

describe("the rows of a map with a fixed key", () => {
  const table: ArgumentSchema = {
    type: "object",
    propertyNames: text(),
    additionalProperties: text(),
    properties: { default: text() },
  };
  const schema: ObjectSchema = { properties: { table } };

  it("a row under the fixed key's name is that key's row, except the row whose key is being typed", () => {
    const state = groupFromValue(schema, { table: { default: "d", other: "o" } }, true);
    const map = state.fields.table;
    if (map.kind !== "map") throw new Error("not a map");
    const frames = [...framesAt(schema, state), mapFrame(table, map)];
    const row = map.rows[0];
    // As read (what is sent, what a lookup sees): the fixed key's row.
    const read = mapRows(table, map, frames);
    expect(read.fixedRows.default).toBe(row);
    expect(read.authored.map((r) => r.id)).toEqual([map.rows[1].id]);
    expect(read.segments).toEqual(["other"]);
    // As shown while its key input has the focus: still an authored row,
    // under a segment of its own, and the fixed key has no row yet.
    const typing = mapRows(table, map, frames, row.id);
    expect(typing.fixedRows).toEqual({});
    expect(typing.authored.map((r) => r.id)).toEqual([row.id, map.rows[1].id]);
    expect(typing.segments).toEqual(["default#1", "other"]);
    // Another row being typed changes nothing for this one.
    expect(mapRows(table, map, frames, map.rows[1].id).fixedRows.default).toBe(row);
    // What the form sends does not depend on where the focus is.
    expect(readForm(schema, state).args).toEqual({ table: { default: "d", other: "o" } });
  });
});
