/* The guided delete dialog (spec 97 §Delete and §Editor UI; ADR-0012
 * decisions 22, 27 and 29; acceptance criteria 28 and 30, UI side): it lists
 * the remaining references and offers cancel, rebind, remove dependents and
 * cascade. A path that cannot be used is shown disabled with its reason;
 * rebind is hidden for `delete_pop`; for a vendor's last product the cascade
 * says that it also deletes the vendor. A choice is handed to the page to
 * preview; the dialog deletes nothing.
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DeleteDialog, type DeleteDialogProps } from "../components/DeleteDialog";
import { offeredPaths, referencesOf, type DeleteAttempt } from "../lib/deleteFlow";
import type { Refusal } from "../lib/editorTypes";
import { BATCH_OF_TWO, deleteCaptured, GIFT_LINK_PATH, LAST_PRODUCT_THEN_ANOTHER } from "./deleteHarness";
import { DELETE_BETA, DELETE_POP, lastProductCaptured } from "./lastProductHarness";

const refusal = deleteCaptured.productRefused().body.refusal!;
const operation = {
  op: "delete_product",
  args: { product_id: "prod_gift_alpha", vendor_id: "vendor_alpha" },
};
const draft = deleteCaptured.open().body.document.parsed;

function setup(props: Partial<DeleteDialogProps> = {}) {
  const onChoose = vi.fn();
  const onCancel = vi.fn();
  const user = userEvent.setup();
  const view = render(
    <DeleteDialog
      refusal={refusal}
      operation={operation}
      document={draft}
      onChoose={onChoose}
      onCancel={onCancel}
      {...props}
    />,
  );
  return { onChoose, onCancel, user, ...view };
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

function options(select: HTMLElement): string[] {
  return Array.from((select as HTMLSelectElement).options).map((o) => o.textContent ?? "");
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

  it("offers the other products of the open draft as rebind targets, same class first", () => {
    setup();
    const select = screen.getByTestId("delete-rebind-target");
    expect(select).toHaveAttribute("data-path", GIFT_LINK_PATH);
    expect(options(select)).toEqual([
      "choose a target…",
      "vendor_alpha/prod_prepaid_alpha (RetailPayment-Card-Prepaid)",
      "vendor_alpha/prod_travel_alpha (RetailPayment-Card-Prepaid)",
      "vendor_merchants_row/prod_card_acceptance (SinkChannelProduct)",
    ]);
    const groups = Array.from(select.querySelectorAll("optgroup")).map((g) => g.label);
    expect(groups).toEqual(["same class (RetailPayment-Card-Prepaid)", "other classes"]);
    // One reference: no picker for all.
    expect(screen.queryByTestId("delete-rebind-all")).toBeNull();
  });

  it("a picked target builds the rebind map, which Rebind sends", async () => {
    const { onChoose, user } = setup();
    await user.selectOptions(
      screen.getByTestId("delete-rebind-target"),
      "vendor_alpha/prod_travel_alpha (RetailPayment-Card-Prepaid)",
    );
    const expected = {
      [GIFT_LINK_PATH]: { vendor_id: "vendor_alpha", product_id: "prod_travel_alpha" },
    };
    expect(JSON.parse((screen.getByTestId("delete-rebind-map") as HTMLTextAreaElement).value)).toEqual(
      expected,
    );
    const rebind = screen.getByTestId("delete-rebind");
    expect(rebind).toBeEnabled();
    await user.click(rebind);
    expect(onChoose).toHaveBeenCalledWith("rebind", expected);

    // Clearing the pick clears the entry, and Rebind waits for a target again.
    await user.selectOptions(screen.getByTestId("delete-rebind-target"), "");
    expect((screen.getByTestId("delete-rebind-map") as HTMLTextAreaElement).value).toBe("");
    expect(screen.getByTestId("delete-rebind")).toBeDisabled();
  });

  it("with several references offers one target for all, and one per reference", async () => {
    const two = twoReferences();
    const { onChoose, user } = setup({ refusal: two });
    expect(screen.getByTestId("delete-dialog").textContent).toContain("2 references remain");
    expect(screen.getAllByTestId("delete-reference")).toHaveLength(2);
    const all = screen.getByTestId("delete-rebind-all");
    await user.selectOptions(all, "vendor_alpha/prod_travel_alpha (RetailPayment-Card-Prepaid)");
    const travel = { vendor_id: "vendor_alpha", product_id: "prod_travel_alpha" };
    expect(JSON.parse((screen.getByTestId("delete-rebind-map") as HTMLTextAreaElement).value)).toEqual({
      "*": travel,
    });
    // A reference without its own target shows that it takes the one for all.
    const perReference = screen.getAllByTestId("delete-rebind-target");
    expect(options(perReference[1])[0]).toBe("the target for all (vendor_alpha/prod_travel_alpha)");
    // One reference gets its own target; the others keep the one for all.
    const prepaid = { vendor_id: "vendor_alpha", product_id: "prod_prepaid_alpha" };
    await user.selectOptions(
      perReference[1],
      "vendor_alpha/prod_prepaid_alpha (RetailPayment-Card-Prepaid)",
    );
    await user.click(screen.getByTestId("delete-rebind"));
    expect(onChoose).toHaveBeenCalledWith("rebind", {
      "*": travel,
      "world.pops[pop_other].product_links[vendor_alpha/prod_gift_alpha]": prepaid,
    });
  });

  it("takes a target typed by hand, and shows it on the reference it is for", async () => {
    const { onChoose, user } = setup();
    const map = screen.getByTestId("delete-rebind-map");
    await user.click(map);
    await user.paste(
      JSON.stringify({ [GIFT_LINK_PATH]: { vendor_id: "vendor_alpha", product_id: "prod_missing" } }),
    );
    const select = screen.getByTestId("delete-rebind-target") as HTMLSelectElement;
    expect(select.selectedOptions[0].textContent).toBe("as typed: vendor_alpha/prod_missing");
    await user.click(screen.getByTestId("delete-rebind"));
    // The dialog does not judge the target: the service does.
    expect(onChoose).toHaveBeenCalledWith("rebind", {
      [GIFT_LINK_PATH]: { vendor_id: "vendor_alpha", product_id: "prod_missing" },
    });
  });

  it("does not send a map whose target is a bare id: a target is the group of ids", async () => {
    const { onChoose, user } = setup();
    const map = screen.getByTestId("delete-rebind-map");
    await user.click(map);
    await user.paste(JSON.stringify({ "*": "prod_travel_alpha" }));
    await user.click(screen.getByTestId("delete-rebind"));
    expect(onChoose).not.toHaveBeenCalled();
    expect(screen.getByTestId("delete-rebind-error")).toHaveTextContent("a bare id is not a target");
    await user.clear(map);
    await user.paste(JSON.stringify({ "*": { product_id: "prod_travel_alpha" } }));
    await user.click(screen.getByTestId("delete-rebind"));
    expect(onChoose).toHaveBeenCalledWith("rebind", { "*": { product_id: "prod_travel_alpha" } });
  });

  it("does not send text that is not a JSON object", async () => {
    const { onChoose, user } = setup();
    const map = screen.getByTestId("delete-rebind-map");
    await user.click(map);
    await user.paste("{oops");
    await user.click(screen.getByTestId("delete-rebind"));
    expect(onChoose).not.toHaveBeenCalled();
    expect(screen.getByTestId("delete-rebind-error")).toHaveTextContent("not valid JSON");
    // A pick replaces the unreadable text.
    await user.selectOptions(
      screen.getByTestId("delete-rebind-target"),
      "vendor_alpha/prod_travel_alpha (RetailPayment-Card-Prepaid)",
    );
    expect(screen.queryByTestId("delete-rebind-error")).toBeNull();
    await user.click(screen.getByTestId("delete-rebind"));
    expect(onChoose).toHaveBeenCalledTimes(1);
  });

  it("shows the refusal of the chosen path with its message, and the author can choose again", async () => {
    const answer = deleteCaptured.productRebindMissing().body.refusal!;
    const attempt: DeleteAttempt = {
      onReference: "rebind",
      rebindMap: { [GIFT_LINK_PATH]: { vendor_id: "vendor_alpha", product_id: "prod_missing" } },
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
    // No picker and no map for a rebind that has no target.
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
    // Cancel never waits.
    expect(screen.getByTestId("delete-cancel")).toBeEnabled();
  });

  it("works without a draft to pick from", () => {
    setup({ document: null });
    expect(options(screen.getByTestId("delete-rebind-target"))).toEqual([
      "no other target in the draft",
    ]);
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

  it("starts again for the question of another delete: its references, its paths, no rebind text carried over", async () => {
    const first = deleteCaptured.batchRefused().body.refusal!;
    const second = deleteCaptured.batchCalendarQuestion().body.refusal!;
    const { user, rerender, onChoose, onCancel } = setup({ refusal: first, operation: BATCH_OF_TWO[0] });
    await user.selectOptions(
      screen.getByTestId("delete-rebind-target"),
      "vendor_alpha/prod_travel_alpha (RetailPayment-Card-Prepaid)",
    );
    expect((screen.getByTestId("delete-rebind-map") as HTMLTextAreaElement).value).toContain("prod_travel_alpha");
    rerender(
      <DeleteDialog
        refusal={second}
        operation={BATCH_OF_TWO[1]}
        choices={offeredPaths(catalog, "delete_calendar")!}
        document={draft}
        onChoose={onChoose}
        onCancel={onCancel}
      />,
    );
    const dialog = screen.getByTestId("delete-dialog");
    expect(dialog).toHaveAttribute("data-op", "delete_calendar");
    expect(screen.getAllByTestId("delete-reference").map((r) => r.getAttribute("data-path"))).toEqual([
      "regions[region_home].calendar_id",
    ]);
    // Rebind cannot be used for the calendar, so its map is not shown at all.
    expect(screen.queryByTestId("delete-rebind-map")).toBeNull();
    expect(screen.getByTestId("delete-rebind")).toBeDisabled();
    expect(screen.getByTestId("delete-remove-dependents")).toBeDisabled();
    await user.click(screen.getByTestId("delete-cascade"));
    expect(onChoose).toHaveBeenLastCalledWith("cascade");
  });

  it("keeps what the author typed while the same question is shown again", async () => {
    const { user, rerender, onChoose, onCancel } = setup();
    await user.selectOptions(
      screen.getByTestId("delete-rebind-target"),
      "vendor_alpha/prod_travel_alpha (RetailPayment-Card-Prepaid)",
    );
    rerender(
      <DeleteDialog refusal={refusal} operation={operation} document={draft} busy onChoose={onChoose} onCancel={onCancel} />,
    );
    expect((screen.getByTestId("delete-rebind-map") as HTMLTextAreaElement).value).toContain("prod_travel_alpha");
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
      document: null,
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
    expect(screen.queryByTestId("delete-rebind-map")).toBeNull();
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
      document: null,
    });
    expect(screen.getByTestId("delete-dialog")).toHaveAttribute("data-op", "delete_pop");
    const row = screen.getByTestId("delete-reference");
    expect(row).toHaveAttribute("data-kind", "deposit_opening_holder");
    expect(screen.queryByTestId("delete-rebind")).toBeNull();
    expect(screen.queryByTestId("delete-rebind-section")).toBeNull();
    expect(screen.queryByTestId("delete-rebind-target")).toBeNull();
    expect(screen.queryByTestId("delete-rebind-map")).toBeNull();
    expect(screen.queryByTestId("delete-unavailable")).toBeNull();
    expect(screen.getByTestId("delete-dialog").textContent).not.toMatch(/rebind/i);
    // The paths that settle it are there.
    expect(screen.getByTestId("delete-cascade")).toBeEnabled();
    await user.click(screen.getByTestId("delete-remove-dependents"));
    expect(onChoose).toHaveBeenCalledWith("remove_dependents");
  });

  it("hides rebind on the refusal alone, whatever the page offers", () => {
    // Every `on_reference` value offered: the refusal still names no rebind.
    setup({ refusal: popRefusal, operation: DELETE_POP, document: null });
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
      document: null,
    });
    expect(screen.queryByTestId("delete-rebind")).toBeNull();
    expect(screen.getByTestId("delete-remove-dependents")).toBeEnabled();
    expect(screen.getByTestId("delete-cascade")).toBeEnabled();
  });
});
