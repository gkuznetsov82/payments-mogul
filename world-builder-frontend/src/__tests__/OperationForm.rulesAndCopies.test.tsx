/* Two things a generated form reads off the entries of the draft (spec 97
 * §Editor UI, ADR-0012 decision 26; the catalog publishes both):
 *
 *   which one     a rule of a profile is addressed by its trigger; when
 *                 several rules share it, the index counts them (`count`) and
 *                 numbers them (`occurrence`), and the form offers the choice
 *   one row each  a map that gives a new id to each entry its key picker
 *                 selects (the copy of each product of a vendor) has one row
 *                 per entry once the vendor is known
 *
 * The entries are the service's own (fixtures/kitCatalog.json). The captured
 * world has no two rules with one trigger and no vendor with two products, so
 * those are made here from a captured entry, in the shape the service answers
 * for such a draft: one entry per rule with the same `id`, `occurrence` 0 and
 * 1, `count` 2 and each rule's `index`; one product entry more with the
 * vendor's id.
 */

import { cleanup, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { numberedOptions, scopedIds } from "../lib/catalogSchema";
import type { ArgumentSchema, ReferenceEntry, ReferenceIndex } from "../lib/editorTypes";
import { accompaniedPicker, coverMap, coveringMaps, newMapRow, rowKey, type MapState } from "../lib/formState";
import { capturedReferences, control, entryOf, entryWith, pick, renderForm } from "./formHarness";

const RULE_MARK = { kind: "posting_rule", profile: "pipeline_profile_id" };

/** The captured references with a second rule on the trigger of the first
 *  posting rule, in the same profile, two places further down the list. */
function withSharedTrigger(): { references: ReferenceIndex; shared: ReferenceEntry; alone: ReferenceEntry } {
  const references = capturedReferences();
  const [shared] = references.posting_rule;
  const alone = references.posting_rule.find(
    (entry) => entry.profile === shared.profile && entry.id !== shared.id,
  )!;
  expect(shared.count).toBe(1);
  expect(alone).toBeDefined();
  shared.count = 2;
  references.posting_rule.push({ ...shared, index: (shared.index as number) + 2, occurrence: 1, count: 2 });
  return { references, shared, alone };
}

/** The captured references with one more product on the first vendor. */
function withSecondProduct(): { references: ReferenceIndex; vendor: string; own: string[]; other: string } {
  const references = capturedReferences();
  const vendor = references.vendor[0].id;
  const first = references.product.find((entry) => entry.vendor === vendor)!;
  references.product.push({ ...first, id: `${first.id}_second`, label: "A second product" });
  const own = references.product.filter((entry) => entry.vendor === vendor).map((entry) => entry.id);
  expect(own).toHaveLength(2);
  const other = references.vendor.find((entry) => entry.id !== vendor)!.id;
  return { references, vendor, own, other };
}

const rowKeys = (map: MapState) => map.rows.map(rowKey);

describe("which of the rules that share a trigger", () => {
  it("numbers the entries of the picked id from the index: one option per rule, with its position", () => {
    const { references, shared, alone } = withSharedTrigger();
    const scope = { profile: shared.profile };
    expect(numberedOptions(references, RULE_MARK, scope, shared.id, "occurrence")).toEqual([
      { value: 0, label: `${shared.label} (position ${shared.index})` },
      { value: 1, label: `${shared.label} (position ${(shared.index as number) + 2})` },
    ]);
    // One rule alone needs no number; an id that is not an entry has none.
    expect(numberedOptions(references, RULE_MARK, scope, alone.id, "occurrence")).toEqual([]);
    expect(numberedOptions(references, RULE_MARK, scope, "typed_by_hand", "occurrence")).toEqual([]);
    expect(numberedOptions(references, RULE_MARK, scope, "", "occurrence")).toEqual([]);
    // The rules of another profile do not count.
    const elsewhere = references.posting_rule.find((entry) => entry.profile !== shared.profile)!;
    expect(numberedOptions(references, RULE_MARK, { profile: elsewhere.profile }, shared.id, "occurrence")).toEqual([]);
    // Only a field the entries carry numbers them.
    expect(numberedOptions(references, RULE_MARK, scope, shared.id, "value_date_offset_days")).toEqual([]);
    expect(numberedOptions(null, RULE_MARK, scope, shared.id, "occurrence")).toEqual([]);
  });

  it("finds the picker a number goes with in the alternatives of the catalog entry", () => {
    for (const name of ["update_posting_rule", "delete_posting_rule", "update_asset_transfer", "delete_asset_transfer"]) {
      expect(accompaniedPicker(entryOf(name).arguments, "occurrence")).toBe("trigger_id");
      expect(accompaniedPicker(entryOf(name).arguments, "index")).toBeNull();
    }
    expect(accompaniedPicker(entryOf("create_pop").arguments, "pop_count")).toBeNull();
  });

  it("offers the rules to choose from when the picked trigger has several, and sends the number", async () => {
    const { references, shared } = withSharedTrigger();
    const { user, submit } = renderForm("update_posting_rule", { references });
    await pick(user, "pipeline_profile_id", shared.profile as string);
    await user.selectOptions(screen.getByLabelText("by trigger / by position"), "by trigger");
    // Before a trigger is picked the number is typed, as for any whole number.
    expect(control("occurrence").tagName).toBe("INPUT");
    expect(control("occurrence")).toHaveAttribute("inputmode", "numeric");
    await pick(user, "trigger_id", shared.id);

    const which = control("occurrence") as HTMLSelectElement;
    expect(which.tagName).toBe("SELECT");
    expect(which).toHaveAttribute("data-numbered", "2");
    expect(Array.from(which.options).map((option) => option.value)).toEqual(["", "0", "1"]);
    expect(which.options[2].textContent).toBe(`1: ${shared.label} (position ${(shared.index as number) + 2})`);
    expect(within(screen.getByTestId("field-occurrence")).getByText("which of 2")).toBeInTheDocument();

    await user.selectOptions(which, "1");
    expect(await submit()).toEqual({
      op: "update_posting_rule",
      args: { pipeline_profile_id: shared.profile, trigger_id: shared.id, occurrence: 1 },
    });
    // Left unset it is not sent: the operation keeps the refusal that asks for it.
    await user.selectOptions(control("occurrence"), "");
    expect((await submit())?.args).toEqual({ pipeline_profile_id: shared.profile, trigger_id: shared.id });
  });

  it("keeps the typed number for a trigger with one rule, and for an id that is not listed", async () => {
    const { references, shared, alone } = withSharedTrigger();
    const { user, submit } = renderForm("delete_posting_rule", { references });
    await pick(user, "pipeline_profile_id", shared.profile as string);
    await user.selectOptions(screen.getByLabelText("by trigger / by position"), "by trigger");
    await pick(user, "trigger_id", alone.id);
    expect(control("occurrence").tagName).toBe("INPUT");
    expect(control("occurrence")).toHaveAttribute("inputmode", "numeric");
    await user.type(control("occurrence"), "0");
    expect((await submit())?.args).toEqual({ pipeline_profile_id: shared.profile, trigger_id: alone.id, occurrence: 0 });

    await user.clear(control("trigger_id"));
    await user.type(control("trigger_id"), "typed_by_hand");
    expect(control("occurrence").tagName).toBe("INPUT");
    expect(control("occurrence")).toHaveAttribute("inputmode", "numeric");
  });

  it("shows a number typed before the trigger was picked, also when no rule has it", async () => {
    const { references, shared } = withSharedTrigger();
    const { submit } = renderForm("update_posting_rule", {
      references,
      initialValues: { pipeline_profile_id: shared.profile, trigger_id: shared.id, occurrence: 5 },
    });
    const which = control("occurrence") as HTMLSelectElement;
    expect(which.value).toBe("5");
    expect(Array.from(which.options).map((option) => option.textContent)).toContain("5 (none of the 2)");
    // What the author gave is sent as given; the operation is the judge.
    expect((await submit())?.args).toEqual({ pipeline_profile_id: shared.profile, trigger_id: shared.id, occurrence: 5 });
  });

  it("is the same for the asset transfers of a profile", async () => {
    const references = capturedReferences();
    const [shared] = references.asset_transfer;
    shared.count = 2;
    references.asset_transfer.push({ ...shared, index: (shared.index as number) + 1, occurrence: 1, count: 2 });
    const { user, submit } = renderForm("delete_asset_transfer", { references });
    await pick(user, "pipeline_profile_id", shared.profile as string);
    await user.selectOptions(screen.getByLabelText("by trigger / by position"), "by trigger");
    await pick(user, "trigger_id", shared.id);
    await user.selectOptions(control("occurrence"), "0");
    expect((await submit())?.args).toEqual({ pipeline_profile_id: shared.profile, trigger_id: shared.id, occurrence: 0 });
  });

  it("leaves a number that goes with no picker of entries as it is", async () => {
    const side: ArgumentSchema = {
      type: "object",
      additionalProperties: false,
      description: "Where it comes from.",
      properties: {
        container_ref: { type: "string", description: "A container." },
        occurrence: { type: "integer", description: "Which one." },
      },
      "x-choice": [{ required: true, options: [{ label: "container", keys: ["container_ref"], with: ["occurrence"] }] }],
    };
    const { user } = renderForm(entryWith({ source: side }, { required: ["source"] }));
    await user.selectOptions(screen.getByLabelText("source: container"), "container");
    await user.type(control("source.container_ref"), "vault");
    expect(control("source.occurrence").tagName).toBe("INPUT");
    expect(control("source.occurrence")).toHaveAttribute("inputmode", "numeric");
  });
});

describe("one row for each entry a map copies", () => {
  const copyMap = () => entryOf("clone_vendor").arguments.properties!.product_id_map;

  it("knows such a map by its shape: keys picked within a scope, values that are new ids", () => {
    expect(Object.keys(coveringMaps(entryOf("clone_vendor").arguments.properties!))).toEqual(["product_id_map"]);
    // Role names, need categories and reference paths are authored, not picked.
    for (const name of ["create_product", "update_product", "delete_vendor", "kit_prepaid_issuer", "set_fx"]) {
      expect(coveringMaps(entryOf(name).arguments.properties!)).toEqual({});
    }
  });

  it("reads the entries of a scope only once the scope has a value", () => {
    const { references, vendor, own } = withSecondProduct();
    const mark = copyMap().propertyNames!["x-ref"]!;
    expect(scopedIds(references, mark, {})).toBeNull();
    expect(scopedIds(references, mark, { vendor: "" })).toBeNull();
    expect(scopedIds(references, mark, { vendor })).toEqual(own);
    expect(scopedIds(references, mark, { vendor: "vendor_nobody_has" })).toEqual([]);
    // A mark with no scope selects no such set.
    expect(scopedIds(references, { kind: "product" }, {})).toBeNull();
  });

  it("covers the ids: adds the missing rows, drops untouched rows of other keys, keeps what was typed", () => {
    const schema = copyMap();
    const empty: MapState = { kind: "map", rows: [] };
    const covered = coverMap(schema, empty, ["a", "b"]);
    expect(rowKeys(covered)).toEqual(["a", "b"]);
    expect(covered.rows.every((row) => row.value.kind === "text" && row.value.text === "")).toBe(true);
    // Nothing to do is the same state, so the form is not changed for it.
    expect(coverMap(schema, covered, ["a", "b"])).toBe(covered);
    expect(coverMap(schema, empty, [])).toBe(empty);

    const typed: MapState = {
      kind: "map",
      rows: [
        { ...covered.rows[0], value: { kind: "text", text: "a_copy" } },
        covered.rows[1],
        { ...newMapRow(schema, "elsewhere"), value: { kind: "text", text: "kept" } },
        newMapRow(schema),
      ],
    };
    const moved = coverMap(schema, typed, ["b", "c"]);
    // `a` has a typed value and stays; the blank row goes; `c` is added.
    expect(rowKeys(moved)).toEqual(["a", "b", "elsewhere", "c"]);
    expect(moved.rows[0].value).toEqual({ kind: "text", text: "a_copy" });
    expect(rowKeys(coverMap(schema, covered, []))).toEqual([]);
  });

  it("fills one row per product when the vendor is picked, and each takes its new id", async () => {
    const { references, vendor, own } = withSecondProduct();
    const { user, submit } = renderForm("clone_vendor", { references });
    expect(screen.getByTestId("field-product_id_map")).toHaveAttribute("data-count", "0");
    await pick(user, "vendor_id", vendor);

    expect(screen.getByTestId("field-product_id_map")).toHaveAttribute("data-count", "2");
    expect((control("product_id_map key 1") as HTMLInputElement).value).toBe(own[0]);
    expect((control("product_id_map key 2") as HTMLInputElement).value).toBe(own[1]);
    expect((control(`product_id_map.${own[0]}`) as HTMLInputElement).value).toBe("");
    // A row without its new id stops the preview: the map covers every product.
    await user.type(control("new_vendor_id"), "vendor_copy");
    expect(await submit()).toBeNull();
    expect(screen.getByTestId(`arg-error-product_id_map.${own[1]}`)).toBeInTheDocument();

    await user.type(control(`product_id_map.${own[0]}`), "prod_copy_one");
    await user.type(control(`product_id_map.${own[1]}`), "prod_copy_two");
    expect(await submit()).toEqual({
      op: "clone_vendor",
      args: {
        vendor_id: vendor,
        new_vendor_id: "vendor_copy",
        product_id_map: { [own[0]]: "prod_copy_one", [own[1]]: "prod_copy_two" },
      },
    });
  });

  it("follows the vendor: untouched rows go with it, a row with a typed id stays", async () => {
    const { references, vendor, own, other } = withSecondProduct();
    const theirs = references.product.filter((entry) => entry.vendor === other).map((entry) => entry.id);
    expect(theirs.length).toBeGreaterThan(0);
    const { user } = renderForm("clone_vendor", { references });
    await pick(user, "vendor_id", vendor);
    await user.type(control(`product_id_map.${own[0]}`), "prod_copy_one");

    await pick(user, "vendor_id", other);
    const keys = () =>
      Array.from(document.querySelectorAll<HTMLInputElement>("input[data-arg-path^='product_id_map.'][data-arg-path$='(key)']"))
        .map((input) => input.value);
    expect(keys()).toEqual([own[0], ...theirs]);
    expect((control(`product_id_map.${own[0]}`) as HTMLInputElement).value).toBe("prod_copy_one");

    // With no vendor the untouched rows are gone, the typed one is still there.
    await user.clear(control("vendor_id"));
    expect(keys()).toEqual([own[0]]);
  });

  it("does not bring back a row the author removed while the vendor stays", async () => {
    const { references, vendor, own } = withSecondProduct();
    const { user } = renderForm("clone_vendor", { references });
    await pick(user, "vendor_id", vendor);
    await user.click(screen.getByRole("button", { name: "Remove row 2 of product_id_map" }));
    expect(screen.getByTestId("field-product_id_map")).toHaveAttribute("data-count", "1");
    await user.type(control("new_vendor_id"), "vendor_copy");
    await user.type(control(`product_id_map.${own[0]}`), "prod_copy_one");
    expect(screen.getByTestId("field-product_id_map")).toHaveAttribute("data-count", "1");
  });

  it("fills the rows of a form opened with the vendor, and leaves the rows of a form opened with a map", () => {
    const { references, vendor, own } = withSecondProduct();
    renderForm("clone_vendor", { references, initialValues: { vendor_id: vendor } });
    expect(screen.getByTestId("field-product_id_map")).toHaveAttribute("data-count", "2");
    expect((control("product_id_map key 2") as HTMLInputElement).value).toBe(own[1]);
    cleanup();

    // The arguments of a call the author edits again: the map is as it was sent.
    renderForm("clone_vendor", {
      references,
      initialValues: { vendor_id: vendor, new_vendor_id: "vendor_copy", product_id_map: { [own[0]]: "prod_copy_one" } },
    });
    expect(screen.getByTestId("field-product_id_map")).toHaveAttribute("data-count", "1");
    expect((control("product_id_map key 1") as HTMLInputElement).value).toBe(own[0]);
  });
});
