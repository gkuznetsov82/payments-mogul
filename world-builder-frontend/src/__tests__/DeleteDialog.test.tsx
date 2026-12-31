/* The guided delete dialog (spec 97 §Delete and §Editor UI; ADR-0012
 * decisions 22, 26, 27 and 29; acceptance criteria 28 and 30, UI side): it
 * lists the remaining references and offers cancel, rebind, remove dependents
 * and cascade. A path that cannot be used is shown disabled with its reason,
 * for every operation that opens the dialog; rebind is hidden for
 * `delete_pop`; for a vendor's last product the cascade says that it also
 * deletes the vendor. Each reference a rebind must settle has its own labeled
 * picker of the targets the draft holds, and the dialog has no raw input. A
 * choice is handed to the page to preview; the dialog deletes nothing.
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DeleteDialog, type DeleteDialogProps } from "../components/DeleteDialog";
import { offeredPaths, referencesOf, type DeleteAttempt } from "../lib/deleteFlow";
import type { Catalog, Refusal } from "../lib/editorTypes";
import {
  BATCH_OF_TWO,
  deleteCaptured,
  GIFT_LINK_PATH,
  LAST_PRODUCT_THEN_ANOTHER,
  PREPAID_LINK_PATH,
} from "./deleteHarness";
import {
  CLEAR_CLAIM,
  DELETE_BETA,
  DELETE_ISSUER_PROFILE,
  DELETE_LEDGER,
  DELETE_POP,
  lastProductCaptured,
} from "./lastProductHarness";

type User = ReturnType<typeof userEvent.setup>;

const refusal = deleteCaptured.productRefused().body.refusal!;
const operation = {
  op: "delete_product",
  args: { product_id: "prod_gift_alpha", vendor_id: "vendor_alpha" },
};
/** The catalog of the open draft: the shape of `rebind_map` of each delete
 *  and the entries of the draft (`helpers.references`). */
const draftCatalog = deleteCaptured.catalog().body;

function setup(props: Partial<DeleteDialogProps> = {}) {
  const onChoose = vi.fn();
  const onCancel = vi.fn();
  const user = userEvent.setup();
  const view = render(
    <DeleteDialog
      refusal={refusal}
      operation={operation}
      catalog={draftCatalog}
      onChoose={onChoose}
      onCancel={onCancel}
      {...props}
    />,
  );
  return { onChoose, onCancel, user, ...view };
}

/** The picker of one reference's new target. */
function picker(path: string = GIFT_LINK_PATH): HTMLInputElement {
  const found = screen
    .getAllByTestId("delete-rebind-target")
    .find((el) => el.getAttribute("data-path") === path);
  if (!found) throw new Error(`no picker for the reference '${path}'`);
  return found as HTMLInputElement;
}

/** The picker that gives a target to every reference that takes `field`. */
function pickerForAll(field: string): HTMLInputElement {
  const found = screen
    .getAllByTestId("delete-rebind-all")
    .find((el) => el.getAttribute("data-field") === field);
  if (!found) throw new Error(`no picker for every reference that takes '${field}'`);
  return found as HTMLInputElement;
}

function listOf(input: HTMLElement): HTMLElement {
  const list = document.getElementById(input.getAttribute("aria-controls") ?? "");
  if (!list) throw new Error("the picker shows no list");
  return list;
}

/** The ids a picker offers, in order. */
async function offeredBy(user: User, input: HTMLElement): Promise<string[]> {
  if (input.getAttribute("role") !== "combobox") return [];
  await user.click(input);
  const ids = within(listOf(input))
    .getAllByRole("option")
    .map((el) => el.getAttribute("data-value") ?? "");
  await user.keyboard("{Escape}");
  return ids;
}

/** Open a picker and choose the entry with this id from its list. */
async function choose(user: User, input: HTMLElement, id: string): Promise<void> {
  await user.click(input);
  const option = within(listOf(input))
    .getAllByRole("option")
    .find((el) => el.getAttribute("data-value") === id);
  if (!option) throw new Error(`the picker does not offer '${id}'`);
  await user.click(option);
}

/** Where each listed reference takes its target from: own, all or none. */
function targetSources(): Record<string, string | null> {
  const out: Record<string, string | null> = {};
  for (const row of screen.getAllByTestId("delete-rebind-target-field")) {
    out[row.getAttribute("data-path") ?? ""] = row.getAttribute("data-target");
  }
  return out;
}

/** The refusal with a second reference to the same product, from another Pop. */
function twoReferences(): Refusal {
  const copy = JSON.parse(JSON.stringify(refusal)) as Refusal;
  const first = (copy.details.references as Record<string, unknown>[])[0];
  (copy.details.references as Record<string, unknown>[]).push({
    ...first,
    path: "world.pops[pop_other].product_links[vendor_alpha/prod_gift_alpha]",
    description: "Pop 'pop_other' links to instrument vendor_alpha/prod_gift_alpha",
    owner: { kind: "pop", id: "pop_other" },
  });
  return copy;
}

/** The reasons the dialog shows, by path. */
function shownReasons(): Record<string, string> {
  const out: Record<string, string> = {};
  for (const row of screen.queryAllByTestId("delete-unavailable-reason")) {
    out[row.getAttribute("data-path") ?? ""] = row.textContent ?? "";
  }
  return out;
}

describe("DeleteDialog", () => {
  it("lists every remaining reference with its path, kind and description", () => {
    setup();
    const dialog = screen.getByTestId("delete-dialog");
    expect(dialog).toHaveAttribute("data-op", "delete_product");
    expect(dialog.textContent).toContain("1 reference remains");
    expect(dialog.textContent).toContain("Nothing is deleted yet");
    const rows = screen.getAllByTestId("delete-reference");
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveAttribute("data-path", GIFT_LINK_PATH);
    expect(rows[0]).toHaveAttribute("data-kind", "product_link");
    expect(within(rows[0]).getByTestId("delete-reference-kind")).toHaveTextContent("product_link");
    expect(within(rows[0]).getByTestId("delete-reference-description")).toHaveTextContent(
      "Pop 'pop_main' links to instrument vendor_alpha/prod_gift_alpha",
    );
    expect(within(rows[0]).getByTestId("delete-reference-path")).toHaveTextContent(GIFT_LINK_PATH);
  });

  it("offers cancel, rebind, remove dependents and cascade, and hands the choice to the page", async () => {
    const { onChoose, onCancel, user } = setup();
    await user.click(screen.getByTestId("delete-remove-dependents"));
    expect(onChoose).toHaveBeenLastCalledWith("remove_dependents");
    await user.click(screen.getByTestId("delete-cascade"));
    expect(onChoose).toHaveBeenLastCalledWith("cascade");
    expect(onCancel).not.toHaveBeenCalled();
    await user.click(screen.getByTestId("delete-cancel"));
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onChoose).toHaveBeenCalledTimes(2);
    // Rebind needs a target first.
    expect(screen.getByTestId("delete-rebind")).toBeDisabled();
  });

  it("gives the reference its own labeled picker of the other products of the draft, and no raw input", async () => {
    const { user } = setup();
    const input = picker();
    // One labeled control: the label names the reference it rebinds.
    expect(screen.getByLabelText(`rebind ${GIFT_LINK_PATH} to`)).toBe(input);
    expect(input).toHaveAttribute("role", "combobox");
    expect(input).toHaveAttribute("data-field", "product_id");
    // The path of the entry of rebind_map it writes.
    expect(input).toHaveAttribute("data-arg-path", `rebind_map.${GIFT_LINK_PATH}.product_id`);
    expect(screen.getByTestId("delete-rebind-target-field").textContent).toContain("picker: product");
    // The valid targets are the entries the catalog lists for that kind,
    // without the product being deleted.
    expect(input).toHaveAttribute("data-entries", "3");
    expect(await offeredBy(user, input)).toEqual([
      "prod_prepaid_alpha",
      "prod_travel_alpha",
      "prod_card_acceptance",
    ]);
    expect(draftCatalog.helpers.references!.product.map((e) => e.id)).toContain("prod_gift_alpha");
    // Each entry says what tells it apart: its vendor and its class.
    await user.click(input);
    const shown = within(listOf(input)).getAllByRole("option").map((o) => o.textContent ?? "");
    expect(shown[0]).toContain("vendor_alpha");
    expect(shown[0]).toContain("RetailPayment-Card-Prepaid");
    expect(shown[2]).toContain("SinkChannelProduct");
    // One reference: no picker for all. And no JSON is typed anywhere.
    expect(screen.queryByTestId("delete-rebind-all")).toBeNull();
    expect(screen.queryByTestId("delete-rebind-map")).toBeNull();
    expect(screen.getByTestId("delete-dialog").querySelector("textarea")).toBeNull();
    expect(screen.getByTestId("delete-dialog").textContent).not.toMatch(/JSON/);
  });

  it("a chosen target is sent as the closed group of the catalog, with the vendor of the product", async () => {
    const { onChoose, user } = setup();
    expect(targetSources()).toEqual({ [GIFT_LINK_PATH]: "none" });
    expect(screen.getByTestId("delete-rebind-status")).toHaveTextContent("no target yet");
    await choose(user, picker(), "prod_travel_alpha");
    expect(picker()).toHaveValue("prod_travel_alpha");
    expect(targetSources()).toEqual({ [GIFT_LINK_PATH]: "own" });
    expect(screen.queryByTestId("delete-rebind-status")).toBeNull();
    expect(screen.getByTestId("delete-rebind-target-filled")).toHaveTextContent("with vendor_id vendor_alpha");
    const rebind = screen.getByTestId("delete-rebind");
    expect(rebind).toBeEnabled();
    await user.click(rebind);
    const expected = {
      [GIFT_LINK_PATH]: { vendor_id: "vendor_alpha", product_id: "prod_travel_alpha" },
    };
    expect(onChoose).toHaveBeenCalledWith("rebind", expected);
    // Every entry is a group of the fields the catalog declares for a target.
    const group = draftCatalog.operations.find((e) => e.name === "delete_product")!.arguments.properties
      .rebind_map.additionalProperties as { properties: Record<string, unknown> };
    for (const key of Object.keys(expected[GIFT_LINK_PATH])) expect(Object.keys(group.properties)).toContain(key);

    // Clearing the picker clears the entry, and Rebind waits for a target again.
    await user.clear(picker());
    expect(screen.getByTestId("delete-rebind")).toBeDisabled();
    expect(screen.getByTestId("delete-rebind")).toHaveAttribute("title", "Choose a target first");
    expect(targetSources()).toEqual({ [GIFT_LINK_PATH]: "none" });
  });

  it("with several references each has its picker, and one more gives a target to all", async () => {
    // The Pop links to two products of the vendor being deleted.
    const vendor = deleteCaptured.vendorRefused().body.refusal!;
    const { onChoose, user } = setup({
      refusal: vendor,
      operation: { op: "delete_vendor", args: { vendor_id: "vendor_alpha" } },
    });
    expect(screen.getByTestId("delete-dialog").textContent).toContain("2 references remain");
    expect(screen.getAllByTestId("delete-rebind-target").map((el) => el.getAttribute("data-path"))).toEqual([
      PREPAID_LINK_PATH,
      GIFT_LINK_PATH,
    ]);
    // A deleted vendor takes its products with it: none of them is a target.
    for (const path of [PREPAID_LINK_PATH, GIFT_LINK_PATH]) {
      expect(await offeredBy(user, picker(path))).toEqual(["prod_card_acceptance"]);
    }
    expect(screen.getByTestId("delete-rebind")).toBeDisabled();

    // One reference chosen: the other is marked, and the dialog says so.
    await choose(user, picker(GIFT_LINK_PATH), "prod_card_acceptance");
    expect(targetSources()).toEqual({ [PREPAID_LINK_PATH]: "none", [GIFT_LINK_PATH]: "own" });
    expect(screen.getByTestId("delete-rebind-missing")).toHaveTextContent("1 reference has no target yet");
    await user.clear(picker(GIFT_LINK_PATH));
    expect(screen.queryByTestId("delete-rebind-missing")).toBeNull();

    // One target for all.
    const all = pickerForAll("product_id");
    expect(screen.getByLabelText("rebind every product reference to")).toBe(all);
    expect(all).toHaveAttribute("data-arg-path", "rebind_map.*.product_id");
    expect(screen.getByTestId("delete-rebind-all-field").textContent).toContain("2 references");
    await choose(user, all, "prod_card_acceptance");
    const channel = { vendor_id: "vendor_merchants_row", product_id: "prod_card_acceptance" };
    // A reference without its own target shows that it takes the one for all.
    expect(targetSources()).toEqual({ [PREPAID_LINK_PATH]: "all", [GIFT_LINK_PATH]: "all" });
    expect(picker(GIFT_LINK_PATH)).toHaveAttribute("placeholder", "the target for all: prod_card_acceptance");
    expect(screen.queryByTestId("delete-rebind-missing")).toBeNull();
    await user.click(screen.getByTestId("delete-rebind"));
    expect(onChoose).toHaveBeenLastCalledWith("rebind", { "*": channel });

    // One reference gets its own target; the other keeps the one for all.
    await user.type(picker(GIFT_LINK_PATH), "prod_made_in_this_batch");
    expect(targetSources()).toEqual({ [PREPAID_LINK_PATH]: "all", [GIFT_LINK_PATH]: "own" });
    await user.click(screen.getByTestId("delete-rebind"));
    expect(onChoose).toHaveBeenLastCalledWith("rebind", {
      "*": channel,
      [GIFT_LINK_PATH]: { product_id: "prod_made_in_this_batch" },
    });
  });

  it("takes an id typed by hand, says that it is not among the entries, and does not judge it", async () => {
    const { onChoose, user } = setup();
    await user.type(picker(), "prod_missing");
    expect(picker()).toHaveAttribute("data-listed", "false");
    expect(screen.getByTestId("delete-dialog").textContent).toContain("sent as typed");
    await user.click(screen.getByTestId("delete-rebind"));
    // The dialog does not judge the target: the service does.
    expect(onChoose).toHaveBeenCalledWith("rebind", { [GIFT_LINK_PATH]: { product_id: "prod_missing" } });
  });

  it("gives each kind of reference the field of the target group that takes it", async () => {
    // The issuers' profile: two products bind it, two fees trigger on its
    // intents and a settlement demand on one of its demands.
    const defaultCatalog = lastProductCaptured.catalog().body;
    const profile = lastProductCaptured.profileRefused().body.refusal!;
    const refs = referencesOf(profile);
    const { onChoose, user } = setup({
      refusal: profile,
      operation: DELETE_ISSUER_PROFILE,
      catalog: defaultCatalog,
      choices: offeredPaths(defaultCatalog, "delete_profile")!,
    });
    const fieldOf = (kind: string) =>
      refs.filter((r) => r.targetKind === kind).map((r) => picker(r.path).getAttribute("data-field"));
    expect(fieldOf("profile")).toEqual(["pipeline_profile_id", "pipeline_profile_id"]);
    expect(fieldOf("intent")).toEqual(["intent_id", "intent_id"]);
    expect(fieldOf("demand")).toEqual(["settlement_demand_id"]);

    // Each picker offers entries of its own kind, without those of the profile.
    const demandRef = refs.find((r) => r.targetKind === "demand")!;
    const demands = await offeredBy(user, picker(demandRef.path));
    expect(demands).toContain("sd_load_pop_to_rail");
    expect(demands).not.toContain("sd_withdraw_issuer_to_rail");
    const profiles = await offeredBy(user, picker(refs[0].path));
    expect(profiles).toContain("funding_rail_pipeline");
    expect(profiles).not.toContain("prepaid_card_pipeline");

    // One picker for all per field that several references take.
    expect(screen.getAllByTestId("delete-rebind-all").map((el) => el.getAttribute("data-field"))).toEqual([
      "pipeline_profile_id",
      "intent_id",
    ]);
    await choose(user, pickerForAll("pipeline_profile_id"), "funding_rail_pipeline");
    await choose(user, pickerForAll("intent_id"), "Load");
    expect(screen.getByTestId("delete-rebind-missing")).toHaveTextContent("1 reference has no target yet");
    expect(targetSources()[demandRef.path]).toBe("none");
    await choose(user, picker(demandRef.path), "sd_load_pop_to_rail");
    expect(screen.queryByTestId("delete-rebind-missing")).toBeNull();
    await user.click(screen.getByTestId("delete-rebind"));
    expect(onChoose).toHaveBeenCalledWith("rebind", {
      "*": { pipeline_profile_id: "funding_rail_pipeline", intent_id: "Load" },
      [demandRef.path]: { settlement_demand_id: "sd_load_pop_to_rail" },
    });
  });

  it("product and vendor references of a deleted vendor: each picker for all gives its own kind its target, and what is sent is what is shown", async () => {
    // The default world with two roles that name the scheme by agent_id: the
    // refusal of `delete_vendor` as the service answers it (two references to
    // its product, two to the vendor).
    const defaultCatalog = lastProductCaptured.catalog().body;
    const roleRef = (owner: string, role: string, kind: "product" | "vendor") => {
      const [vendorId, productId] = owner.split("/");
      const base = `world.vendor_agents[${vendorId}].products[${productId}].pipeline_role_bindings.entity_roles.${role}`;
      return {
        path: kind === "vendor" ? `${base}.agent_id` : base,
        kind: "role_selector",
        description: `product ${owner} binds role '${role}'`,
        owner: { kind: "product", id: owner },
        target_kind: kind,
        target:
          kind === "vendor"
            ? { vendor_id: "vendor_scheme" }
            : { vendor_id: "vendor_scheme", product_id: "prod_scheme_access" },
        current: kind === "vendor" ? "vendor_scheme" : "prod_scheme_access",
      };
    };
    const listed = [
      roleRef("vendor_alpha/prod_prepaid_alpha", "scheme_access_product", "product"),
      roleRef("vendor_beta/prod_prepaid_beta", "scheme_access_product", "product"),
      roleRef("vendor_acquirer_row/prod_acquiring", "scheme_agent", "vendor"),
      roleRef("vendor_processor/prod_processor_services", "scheme_agent", "vendor"),
    ];
    const [product1, product2, vendor1, vendor2] = listed.map((ref) => ref.path);
    const vendorRefusal: Refusal = {
      reason: "references_remain",
      message: "delete_vendor: vendor 'vendor_scheme' is still referenced in 4 place(s)",
      operation: "delete_vendor",
      index: 0,
      from_kit: null,
      details: {
        target: { kind: "vendor", vendor_id: "vendor_scheme" },
        references: listed,
        choices: ["cancel", "rebind", "remove_dependents", "cascade"],
        unavailable: {},
        also_deletes: [],
      },
    };
    const { onChoose, user } = setup({
      refusal: vendorRefusal,
      operation: { op: "delete_vendor", args: { vendor_id: "vendor_scheme" } },
      catalog: defaultCatalog,
      choices: offeredPaths(defaultCatalog, "delete_vendor")!,
    });
    expect(screen.getAllByTestId("delete-rebind-all").map((el) => el.getAttribute("data-field"))).toEqual([
      "product_id",
      "vendor_id",
    ]);

    // A product for all: the product references take it, with its vendor.
    // The references to the vendor do not: the vendor of a product chosen
    // for other references is not a vendor chosen for them.
    await choose(user, pickerForAll("product_id"), "prod_acquiring");
    const allProduct = screen
      .getAllByTestId("delete-rebind-all-field")
      .find((el) => el.getAttribute("data-field") === "product_id")!;
    expect(within(allProduct).getByTestId("delete-rebind-all-filled")).toHaveTextContent(
      "with vendor_id vendor_acquirer_row",
    );
    expect(targetSources()).toEqual({ [product1]: "all", [product2]: "all", [vendor1]: "none", [vendor2]: "none" });
    expect(picker(product1)).toHaveAttribute("placeholder", "the target for all: prod_acquiring");
    expect(screen.getByTestId("delete-rebind-missing")).toHaveTextContent("2 references have no target yet");
    const acquiring = { product_id: "prod_acquiring", vendor_id: "vendor_acquirer_row" };
    await user.click(screen.getByTestId("delete-rebind"));
    expect(onChoose).toHaveBeenLastCalledWith("rebind", { [product1]: acquiring, [product2]: acquiring });

    // A vendor for all, beside it: the vendor references take that vendor,
    // and the product references keep the product with ITS vendor.
    await choose(user, pickerForAll("vendor_id"), "vendor_processor");
    expect(within(allProduct).getByTestId("delete-rebind-all-filled")).toHaveTextContent(
      "with vendor_id vendor_acquirer_row",
    );
    expect(targetSources()).toEqual({ [product1]: "all", [product2]: "all", [vendor1]: "all", [vendor2]: "all" });
    expect(picker(vendor1)).toHaveAttribute("placeholder", "the target for all: vendor_processor");
    expect(screen.queryByTestId("delete-rebind-missing")).toBeNull();
    await user.click(screen.getByTestId("delete-rebind"));
    expect(onChoose).toHaveBeenLastCalledWith("rebind", {
      [product1]: acquiring,
      [product2]: acquiring,
      [vendor1]: { vendor_id: "vendor_processor" },
      [vendor2]: { vendor_id: "vendor_processor" },
    });

    // A reference with its own target keeps it.
    await choose(user, picker(vendor2), "vendor_alpha");
    expect(targetSources()[vendor2]).toBe("own");
    await user.click(screen.getByTestId("delete-rebind"));
    expect(onChoose).toHaveBeenLastCalledWith("rebind", {
      [product1]: acquiring,
      [product2]: acquiring,
      [vendor1]: { vendor_id: "vendor_processor" },
      [vendor2]: { vendor_id: "vendor_alpha" },
    });
  });

  it("narrows a picker by the arguments of the delete: the other ledgers of the same profile", async () => {
    const defaultCatalog = lastProductCaptured.catalog().body;
    const ledger = lastProductCaptured.ledgerRefused().body.refusal!;
    const refs = referencesOf(ledger);
    const { onChoose, user } = setup({
      refusal: ledger,
      operation: DELETE_LEDGER,
      catalog: defaultCatalog,
      choices: offeredPaths(defaultCatalog, "delete_ledger")!,
    });
    const inProfile = defaultCatalog.helpers
      .references!.ledger.filter((e) => e.profile === DELETE_LEDGER.args.pipeline_profile_id)
      .map((e) => e.id)
      .filter((id) => id !== DELETE_LEDGER.args.ledger_ref);
    expect(inProfile.length).toBeGreaterThan(0);
    expect(inProfile.length).toBeLessThan(defaultCatalog.helpers.references!.ledger.length - 1);
    expect(await offeredBy(user, picker(refs[0].path))).toEqual(inProfile);
    expect(refs.length).toBeGreaterThan(1);
    expect(await offeredBy(user, pickerForAll("ledger_ref"))).toEqual(inProfile);
    await choose(user, pickerForAll("ledger_ref"), inProfile[0]);
    await user.click(screen.getByTestId("delete-rebind"));
    expect(onChoose).toHaveBeenCalledWith("rebind", { "*": { ledger_ref: inProfile[0] } });
  });

  it("shows the refusal of the chosen path with its message, and the author can choose again", async () => {
    const answer = deleteCaptured.productRebindMissing().body.refusal!;
    const attempt: DeleteAttempt = {
      onReference: "rebind",
      rebindMap: { [GIFT_LINK_PATH]: { product_id: "prod_missing" } },
      status: 422,
      reason: answer.reason,
      message: answer.message,
      path: GIFT_LINK_PATH,
    };
    const { onChoose, user } = setup({ attempt });
    const error = screen.getByTestId("delete-attempt-error");
    expect(error).toHaveAttribute("data-reason", "rebind_target_invalid");
    expect(error).toHaveAttribute("data-on-reference", "rebind");
    expect(screen.getByTestId("delete-attempt-message")).toHaveTextContent(
      "product 'prod_missing' is not in the document",
    );
    expect(error.textContent).toContain("The draft is unchanged");
    expect(screen.getByTestId("delete-reference")).toHaveAttribute("data-refused", "true");
    // Every path is still there.
    await user.click(screen.getByTestId("delete-remove-dependents"));
    expect(onChoose).toHaveBeenLastCalledWith("remove_dependents");
  });

  it("shows a path that cannot be used disabled, with the reason, before the author chooses", async () => {
    // A region cannot stand without its calendar, and the draft has no other calendar.
    const calendar = deleteCaptured.calendarRefused().body.refusal!;
    const { onChoose, user } = setup({
      refusal: calendar,
      operation: { op: "delete_calendar", args: { calendar_id: "cal_main" } },
    });
    const details = calendar.details as { unavailable: Record<string, string> };
    for (const [id, path] of [
      ["delete-rebind", "rebind"],
      ["delete-remove-dependents", "remove_dependents"],
    ]) {
      const button = screen.getByTestId(id);
      expect(button).toBeDisabled();
      expect(button).toHaveAttribute("data-unavailable", "true");
      expect(button).toHaveAttribute("title", `Cannot be used: ${details.unavailable[path]}`);
      // The reason is on the page, and the button points at it.
      const why = document.getElementById(button.getAttribute("aria-describedby")!)!;
      expect(why).toHaveAttribute("data-path", path);
      expect(why.textContent).toContain(details.unavailable[path]);
    }
    expect(shownReasons().remove_dependents).toContain("Remove dependents cannot be used.");
    expect(shownReasons().remove_dependents).toContain("no dependent row to remove");
    expect(shownReasons().rebind).toContain("Rebind cannot be used.");
    expect(shownReasons().rebind).toContain("regions[region_home].calendar_id");
    // No picker for a rebind that has no target.
    expect(screen.queryByTestId("delete-rebind-section")).toBeNull();
    expect(screen.queryByTestId("delete-rebind-target")).toBeNull();
    // A click on a disabled path chooses nothing.
    await user.click(screen.getByTestId("delete-remove-dependents"));
    expect(onChoose).not.toHaveBeenCalled();

    // The cascade can be used, and says what else it deletes.
    const cascade = screen.getByTestId("delete-cascade");
    expect(cascade).toBeEnabled();
    expect(cascade).toHaveAttribute("data-unavailable", "false");
    expect(cascade).toHaveTextContent("Cascade: also delete region 'region_home'");
    await user.click(cascade);
    expect(onChoose).toHaveBeenLastCalledWith("cascade");
  });

  it("keeps the reasons when the refused path is shown as the last attempt", () => {
    const calendar = deleteCaptured.calendarRefused().body.refusal!;
    const answer = deleteCaptured.calendarRemoveDependentsBlocked().body.refusal!;
    setup({
      refusal: calendar,
      operation: { op: "delete_calendar", args: { calendar_id: "cal_main" } },
      unavailable: answer.details.unavailable as Record<string, string>,
      attempt: {
        onReference: "remove_dependents",
        rebindMap: null,
        status: 422,
        reason: answer.reason,
        message: answer.message,
        path: null,
      },
    });
    expect(screen.getByTestId("delete-remove-dependents")).toBeDisabled();
    expect(screen.getByTestId("delete-cascade")).toBeEnabled();
    expect(screen.getByTestId("delete-attempt-message")).toHaveTextContent(
      "cannot settle 1 reference(s)",
    );
    expect(Object.keys(shownReasons()).sort()).toEqual(["rebind", "remove_dependents"]);
  });

  it("the reasons it is given win over those of the refusal", () => {
    // Every path of the refusal can be used; the page learned later that one cannot.
    setup({ unavailable: { remove_dependents: "the service said no" } });
    expect(screen.getByTestId("delete-remove-dependents")).toBeDisabled();
    expect(shownReasons()).toEqual({
      remove_dependents: "Remove dependents cannot be used. the service said no",
    });
    expect(screen.getByTestId("delete-rebind-section")).toBeInTheDocument();
    expect(screen.getByTestId("delete-cascade")).toBeEnabled();
    expect(screen.getByTestId("delete-cascade")).toHaveTextContent(/^Cascade$/);
    expect(screen.queryByTestId("delete-cascade-also")).toBeNull();
  });

  it("does not show a path the refusal neither offers nor gives a reason for, nor one the operation does not take", () => {
    const withdrawn = JSON.parse(JSON.stringify(refusal)) as Refusal;
    withdrawn.details.choices = ["cancel", "rebind", "cascade"];
    const { unmount } = setup({ refusal: withdrawn });
    expect(screen.queryByTestId("delete-remove-dependents")).toBeNull();
    expect(screen.getByTestId("delete-cascade")).toBeInTheDocument();
    expect(screen.getByTestId("delete-rebind")).toBeInTheDocument();
    expect(screen.getByTestId("delete-cancel")).toBeInTheDocument();
    expect(screen.queryByTestId("delete-unavailable")).toBeNull();
    unmount();
    setup({ choices: ["refuse", "cascade"] });
    expect(screen.queryByTestId("delete-remove-dependents")).toBeNull();
    expect(screen.queryByTestId("delete-rebind")).toBeNull();
    expect(screen.queryByTestId("delete-rebind-target")).toBeNull();
    expect(screen.getByTestId("delete-cascade")).toBeInTheDocument();
    // Cancel is always there.
    expect(screen.getByTestId("delete-cancel")).toBeInTheDocument();
  });

  it("lists the references it is given, and waits while a preview runs", () => {
    const merged = [
      ...referencesOf(refusal),
      ...referencesOf(twoReferences()).slice(1),
    ];
    setup({ references: merged, busy: true });
    expect(screen.getAllByTestId("delete-reference")).toHaveLength(2);
    expect(screen.getByTestId("delete-dialog")).toHaveAttribute("data-reference-count", "2");
    expect(screen.getByTestId("delete-remove-dependents")).toBeDisabled();
    expect(screen.getByTestId("delete-cascade")).toBeDisabled();
    for (const input of screen.getAllByTestId("delete-rebind-target")) expect(input).toBeDisabled();
    // Cancel never waits.
    expect(screen.getByTestId("delete-cancel")).toBeEnabled();
  });

  it("is a text field when the draft holds no other target, and still sends the closed group", async () => {
    const bare = JSON.parse(JSON.stringify(draftCatalog)) as Catalog;
    bare.helpers.references = { ...bare.helpers.references, product: [] };
    const { onChoose, user } = setup({ catalog: bare });
    const input = picker();
    expect(input).not.toHaveAttribute("role", "combobox");
    expect(input).toHaveAttribute("data-entries", "0");
    expect(input).toHaveAttribute("placeholder", "no other target in the draft; type an id");
    await user.type(input, "prod_made_in_this_batch");
    await user.click(screen.getByTestId("delete-rebind"));
    expect(onChoose).toHaveBeenCalledWith("rebind", {
      [GIFT_LINK_PATH]: { product_id: "prod_made_in_this_batch" },
    });
  });

  it("without the catalog's shape of rebind_map there is nothing to build a map from, and it says so", () => {
    setup({ catalog: null });
    expect(screen.queryByTestId("delete-rebind-target")).toBeNull();
    expect(screen.getByTestId("delete-rebind-no-shape")).toHaveTextContent("no rebind_map shape");
    expect(screen.getByTestId("delete-rebind")).toBeDisabled();
    // The other paths do not depend on it.
    expect(screen.getByTestId("delete-remove-dependents")).toBeEnabled();
    expect(screen.getByTestId("delete-cascade")).toBeEnabled();
  });

  it("says so when the target group has no field for a kind of reference", () => {
    const odd = JSON.parse(JSON.stringify(refusal)) as Refusal;
    (odd.details.references as Record<string, unknown>[])[0].target_kind = "calendar";
    setup({ refusal: odd });
    expect(screen.queryByTestId("delete-rebind-target")).toBeNull();
    expect(screen.getByTestId("delete-rebind-no-field")).toHaveTextContent(
      "no target field for a reference to a calendar",
    );
    expect(screen.getByTestId("delete-rebind")).toBeDisabled();
  });
});

/* Spec 97 §Delete: the paths a refusal names hold for the batch the delete is
 * in. The refusals are those the service gave for batches of two operations. */
describe("DeleteDialog: a delete inside a batch", () => {
  const catalog = deleteCaptured.catalog().body;

  it("disables the cascade a later operation rules out, with where the batch is refused, and offers remove dependents", async () => {
    const inBatch = deleteCaptured.channelBatchRefused().body.refusal!;
    const { onChoose, user } = setup({
      refusal: inBatch,
      operation: LAST_PRODUCT_THEN_ANOTHER[0],
      choices: offeredPaths(catalog, "delete_product")!,
    });
    const cascade = screen.getByTestId("delete-cascade");
    expect(cascade).toBeDisabled();
    expect(cascade).toHaveAttribute("data-unavailable", "true");
    expect(cascade).toHaveAttribute("aria-describedby", "wb-delete-why-cascade");
    const reasons = shownReasons();
    expect(Object.keys(reasons).sort()).toEqual(["cascade", "rebind"]);
    expect(reasons.cascade).toContain("Cascade cannot be used.");
    expect(reasons.cascade).toContain("the batch is refused at operation 2 (create_product)");
    expect(reasons.cascade).toContain("vendor 'vendor_merchants_row' is not in the document");
    // An unusable cascade promises nothing more.
    expect(screen.queryByTestId("delete-cascade-also")).toBeNull();
    // The vendor stands in this batch: the product goes with its dependents.
    const remove = screen.getByTestId("delete-remove-dependents");
    expect(remove).toBeEnabled();
    expect(remove).toHaveAttribute("data-unavailable", "false");
    expect(screen.getByTestId("delete-rebind")).toBeDisabled();
    await user.click(cascade);
    expect(onChoose).not.toHaveBeenCalled();
    await user.click(remove);
    expect(onChoose).toHaveBeenCalledWith("remove_dependents");
  });

  it("starts again for the question of another delete: its references, its paths, no target carried over", async () => {
    const first = deleteCaptured.batchRefused().body.refusal!;
    const second = deleteCaptured.batchCalendarQuestion().body.refusal!;
    const { user, rerender, onChoose, onCancel } = setup({ refusal: first, operation: BATCH_OF_TWO[0] });
    await choose(user, picker(), "prod_travel_alpha");
    expect(picker()).toHaveValue("prod_travel_alpha");
    rerender(
      <DeleteDialog
        refusal={second}
        operation={BATCH_OF_TWO[1]}
        choices={offeredPaths(catalog, "delete_calendar")!}
        catalog={catalog}
        onChoose={onChoose}
        onCancel={onCancel}
      />,
    );
    const dialog = screen.getByTestId("delete-dialog");
    expect(dialog).toHaveAttribute("data-op", "delete_calendar");
    expect(screen.getAllByTestId("delete-reference").map((r) => r.getAttribute("data-path"))).toEqual([
      "regions[region_home].calendar_id",
    ]);
    // Rebind cannot be used for the calendar, so it has no picker at all.
    expect(screen.queryByTestId("delete-rebind-target")).toBeNull();
    expect(screen.getByTestId("delete-rebind")).toBeDisabled();
    expect(screen.getByTestId("delete-remove-dependents")).toBeDisabled();
    await user.click(screen.getByTestId("delete-cascade"));
    expect(onChoose).toHaveBeenLastCalledWith("cascade");
    // Back on the first question: it starts again, with nothing chosen.
    rerender(
      <DeleteDialog
        refusal={first}
        operation={BATCH_OF_TWO[0]}
        catalog={catalog}
        onChoose={onChoose}
        onCancel={onCancel}
      />,
    );
    expect(picker()).toHaveValue("");
    expect(screen.getByTestId("delete-rebind")).toBeDisabled();
  });

  it("keeps what the author typed while the same question is shown again", async () => {
    const { user, rerender, onChoose, onCancel } = setup();
    await choose(user, picker(), "prod_travel_alpha");
    rerender(
      <DeleteDialog refusal={refusal} operation={operation} catalog={catalog} busy onChoose={onChoose} onCancel={onCancel} />,
    );
    expect(picker()).toHaveValue("prod_travel_alpha");
    expect(screen.getByTestId("delete-rebind-target-filled")).toHaveTextContent("with vendor_id vendor_alpha");
  });
});

/* Spec 97 acceptance criterion 28, in the dialog: on the default world
 * unchanged, deleting a linked product offers cascade and shows rebind and
 * remove dependents as unavailable with the reason; the cascade says that it
 * also deletes the vendor. The refusal is the one the service gave. */
describe("DeleteDialog: a vendor's last product (criterion 28)", () => {
  const catalog = lastProductCaptured.catalog().body;
  const lastProduct = lastProductCaptured.productRefused().body.refusal!;
  const LAST = "'prod_prepaid_beta' is the last product of vendor 'vendor_beta'";

  function setupLast(props: Partial<DeleteDialogProps> = {}) {
    return setup({
      refusal: lastProduct,
      operation: DELETE_BETA,
      choices: offeredPaths(catalog, "delete_product")!,
      catalog,
      ...props,
    });
  }

  it("lists the references, the link of the Pop among them", () => {
    setupLast();
    const rows = screen.getAllByTestId("delete-reference");
    expect(rows.map((r) => r.getAttribute("data-kind"))).toEqual([
      "product_link",
      "deposit_opening_holder",
      "deposit_opening_holder",
    ]);
    expect(rows[0]).toHaveAttribute(
      "data-path",
      "world.pops[pop_main].product_links[vendor_beta/prod_prepaid_beta]",
    );
    expect(screen.getByTestId("delete-heading")).toHaveTextContent("3 references remain");
  });

  it("offers the cascade and says that it also deletes the vendor", async () => {
    const { onChoose, user } = setupLast();
    const cascade = screen.getByTestId("delete-cascade");
    expect(cascade).toBeEnabled();
    expect(cascade).toHaveTextContent("Cascade: also delete vendor 'vendor_beta'");
    expect(screen.getByTestId("delete-cascade-also")).toHaveTextContent(
      "Cascade also deletes vendor 'vendor_beta'.",
    );
    // The chosen path goes to the page, which previews it before any confirm.
    await user.click(cascade);
    expect(onChoose).toHaveBeenCalledTimes(1);
    expect(onChoose).toHaveBeenCalledWith("cascade");
    // What that preview lists is the service's: the product, then its vendor.
    const removed = lastProductCaptured.productCascadeRemoved().body.removed;
    expect(removed.slice(0, 2).map((r) => [r.kind, r.id])).toEqual([
      ["product", "vendor_beta/prod_prepaid_beta"],
      ["vendor", "vendor_beta"],
    ]);
  });

  it("shows rebind and remove dependents as unavailable, with the reason", async () => {
    const { onChoose, user } = setupLast();
    for (const id of ["delete-rebind", "delete-remove-dependents"]) {
      const button = screen.getByTestId(id);
      expect(button).toBeDisabled();
      expect(button).toHaveAttribute("data-unavailable", "true");
      expect(button.getAttribute("title")).toContain(LAST);
      await user.click(button);
    }
    expect(onChoose).not.toHaveBeenCalled();
    const reasons = shownReasons();
    expect(Object.keys(reasons).sort()).toEqual(["rebind", "remove_dependents"]);
    expect(reasons.rebind).toContain("Rebind cannot be used.");
    expect(reasons.remove_dependents).toContain("Remove dependents cannot be used.");
    for (const why of Object.values(reasons)) {
      expect(why).toContain(LAST);
      expect(why).toContain("adds another product to the vendor or deletes the vendor");
    }
    // Nothing to pick for a path that cannot be used.
    expect(screen.queryByTestId("delete-rebind-section")).toBeNull();
    expect(screen.queryByTestId("delete-rebind-target")).toBeNull();
    expect(screen.getByTestId("delete-cancel")).toBeEnabled();
  });

  it("says the same when a rebind was asked for with a map: the refusal is the product's, not the map's", () => {
    const asked = lastProductCaptured.productRebindRefused().body.refusal!;
    expect(asked.reason).toBe("would_leave_vendor_without_product");
    setupLast({ refusal: asked });
    expect(screen.getByTestId("delete-cascade")).toBeEnabled();
    expect(screen.getByTestId("delete-cascade")).toHaveTextContent("Cascade: also delete vendor 'vendor_beta'");
    expect(screen.getByTestId("delete-rebind")).toBeDisabled();
    expect(screen.queryByTestId("delete-rebind-target")).toBeNull();
    const reasons = shownReasons();
    expect(reasons.rebind).toContain(LAST);
    expect(reasons.remove_dependents).toContain(LAST);
  });

  it("says the same when the author asked for a path that cannot be used", () => {
    const asked = lastProductCaptured.productRemoveDependentsRefused().body.refusal!;
    expect(asked.reason).toBe("would_leave_vendor_without_product");
    setupLast({ refusal: asked });
    expect(screen.getByTestId("delete-cascade")).toHaveTextContent("also delete vendor 'vendor_beta'");
    expect(screen.getByTestId("delete-remove-dependents")).toBeDisabled();
    expect(screen.getByTestId("delete-rebind")).toBeDisabled();
    expect(Object.keys(shownReasons()).sort()).toEqual(["rebind", "remove_dependents"]);
  });

  it("offers the cascade also when nothing references the product", async () => {
    const solo = lastProductCaptured.soloRefused().body.refusal!;
    const { onChoose, user } = setupLast({
      refusal: solo,
      operation: { op: "delete_product", args: { product_id: "prod_solo", vendor_id: "vendor_solo" } },
    });
    expect(screen.getByTestId("delete-dialog")).toHaveAttribute("data-reference-count", "0");
    expect(screen.getByTestId("delete-heading")).toHaveTextContent(
      "No reference remains. Choose how to delete it",
    );
    expect(screen.queryByTestId("delete-references")).toBeNull();
    expect(screen.getByTestId("delete-remove-dependents")).toBeDisabled();
    expect(shownReasons().remove_dependents).toContain(
      "'prod_solo' is the last product of vendor 'vendor_solo'",
    );
    await user.click(screen.getByTestId("delete-cascade"));
    expect(onChoose).toHaveBeenCalledWith("cascade");
    expect(screen.getByTestId("delete-cascade")).toHaveTextContent(
      "Cascade: also delete vendor 'vendor_solo'",
    );
  });

  it("names how many more entities a wide cascade deletes, and lists them", () => {
    const wide = JSON.parse(JSON.stringify(lastProduct)) as Refusal;
    wide.details.also_deletes = [
      { kind: "product", vendor_id: "v", product_id: "p" },
      { kind: "vendor", vendor_id: "v" },
      { kind: "region", region_id: "r" },
    ];
    setupLast({ refusal: wide });
    expect(screen.getByTestId("delete-cascade")).toHaveTextContent("Cascade: also delete 3 more entities");
    expect(screen.getByTestId("delete-cascade-also")).toHaveTextContent(
      "Cascade also deletes product 'v/p', vendor 'v', region 'r'.",
    );
  });
});

/* Spec 97 acceptance criterion 30, in the dialog: `delete_pop` on a banked
 * Pop does not offer rebind. */
describe("DeleteDialog: delete_pop (criterion 30)", () => {
  const catalog = lastProductCaptured.catalog().body;
  const popRefusal = lastProductCaptured.popRefused().body.refusal!;

  it("hides rebind: no button, no picker, no map, and no reason for a path that is none", async () => {
    const { onChoose, user } = setup({
      refusal: popRefusal,
      operation: DELETE_POP,
      choices: offeredPaths(catalog, "delete_pop")!,
      catalog,
    });
    expect(screen.getByTestId("delete-dialog")).toHaveAttribute("data-op", "delete_pop");
    const row = screen.getByTestId("delete-reference");
    expect(row).toHaveAttribute("data-kind", "deposit_opening_holder");
    expect(screen.queryByTestId("delete-rebind")).toBeNull();
    expect(screen.queryByTestId("delete-rebind-section")).toBeNull();
    expect(screen.queryByTestId("delete-rebind-target")).toBeNull();
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.queryByTestId("delete-unavailable")).toBeNull();
    expect(screen.getByTestId("delete-dialog").textContent).not.toMatch(/rebind/i);
    // The paths that settle it are there.
    expect(screen.getByTestId("delete-cascade")).toBeEnabled();
    await user.click(screen.getByTestId("delete-remove-dependents"));
    expect(onChoose).toHaveBeenCalledWith("remove_dependents");
  });

  it("hides rebind on the refusal alone, whatever the page offers", () => {
    // Every `on_reference` value offered: the refusal still names no rebind.
    setup({ refusal: popRefusal, operation: DELETE_POP, catalog });
    expect(screen.queryByTestId("delete-rebind")).toBeNull();
    expect(screen.queryByTestId("delete-rebind-section")).toBeNull();
    expect(screen.getByTestId("delete-remove-dependents")).toBeEnabled();
  });

  it("hides rebind on the catalog entry alone, for a refusal that names no paths", () => {
    const bare = JSON.parse(JSON.stringify(popRefusal)) as Refusal;
    delete bare.details.choices;
    delete bare.details.unavailable;
    setup({
      refusal: bare,
      operation: DELETE_POP,
      choices: offeredPaths(catalog, "delete_pop")!,
      catalog,
    });
    expect(screen.queryByTestId("delete-rebind")).toBeNull();
    expect(screen.getByTestId("delete-remove-dependents")).toBeEnabled();
    expect(screen.getByTestId("delete-cascade")).toBeEnabled();
  });
});

/* Spec 97 §Editor UI: a path that cannot be used is shown disabled with its
 * reason, for every operation that opens the dialog. `clear_product_claim`
 * takes two paths; its refusal says why the two others are none of its own. */
describe("DeleteDialog: clear_product_claim", () => {
  const catalog = lastProductCaptured.catalog().body;
  const claimRefusal = lastProductCaptured.claimRefused().body.refusal!;
  const taken = offeredPaths(catalog, "clear_product_claim")!;

  it("shows rebind and cascade disabled with the reason the refusal gives, and offers remove dependents", async () => {
    expect(taken).toEqual(["refuse", "remove_dependents"]);
    const { onChoose, user } = setup({
      refusal: claimRefusal,
      operation: CLEAR_CLAIM,
      choices: taken,
      catalog,
    });
    expect(screen.getByTestId("delete-dialog")).toHaveAttribute("data-op", "clear_product_claim");
    expect(screen.getAllByTestId("delete-reference").map((r) => r.getAttribute("data-kind"))).toEqual([
      "settlement_claim_ref",
      "deposit_opening",
    ]);
    const details = claimRefusal.details as { unavailable: Record<string, string> };
    for (const [id, path, label] of [
      ["delete-rebind", "rebind", "Rebind"],
      ["delete-cascade", "cascade", "Cascade"],
    ]) {
      const button = screen.getByTestId(id);
      expect(button).toBeDisabled();
      expect(button).toHaveAttribute("data-unavailable", "true");
      expect(button).toHaveAttribute("title", `Cannot be used: ${details.unavailable[path]}`);
      const why = document.getElementById(button.getAttribute("aria-describedby")!)!;
      expect(why).toHaveAttribute("data-path", path);
      expect(why.textContent).toContain(`${label} cannot be used.`);
      expect(why.textContent).toContain(details.unavailable[path]);
      await user.click(button);
    }
    expect(onChoose).not.toHaveBeenCalled();
    expect(Object.keys(shownReasons()).sort()).toEqual(["cascade", "rebind"]);
    expect(shownReasons().rebind).toContain("set_settlement_claim_ref");
    // A path that cannot be used has no picker and promises nothing.
    expect(screen.queryByTestId("delete-rebind-section")).toBeNull();
    expect(screen.queryByTestId("delete-rebind-target")).toBeNull();
    expect(screen.queryByTestId("delete-cascade-also")).toBeNull();
    expect(screen.getByTestId("delete-cascade")).toHaveTextContent(/^Cascade$/);
    expect(screen.getByTestId("delete-dialog").textContent).not.toContain("and rebinds");
    // The path of its own.
    const remove = screen.getByTestId("delete-remove-dependents");
    expect(remove).toBeEnabled();
    await user.click(remove);
    expect(onChoose).toHaveBeenCalledWith("remove_dependents");
  });

  it("shows the same whatever the page says the operation takes", () => {
    // Every `on_reference` value offered: the reasons of the refusal still hold.
    setup({ refusal: claimRefusal, operation: CLEAR_CLAIM, catalog });
    expect(screen.getByTestId("delete-rebind")).toBeDisabled();
    expect(screen.getByTestId("delete-cascade")).toBeDisabled();
    expect(screen.getByTestId("delete-remove-dependents")).toBeEnabled();
    expect(Object.keys(shownReasons()).sort()).toEqual(["cascade", "rebind"]);
  });
});
