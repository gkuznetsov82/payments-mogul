/* The guided delete dialog (spec 97 §Delete and §Editor UI; ADR-0012
 * decision 22): it lists the remaining references and offers cancel, rebind,
 * remove dependents and cascade. A choice is handed to the page to preview;
 * the dialog deletes nothing.
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DeleteDialog, type DeleteDialogProps } from "../components/DeleteDialog";
import { referencesOf, type DeleteAttempt } from "../lib/deleteFlow";
import type { Refusal } from "../lib/editorTypes";
import { deleteCaptured, GIFT_LINK_PATH } from "./deleteHarness";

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

  it("disables a path the service said cannot settle the references", () => {
    const calendar = deleteCaptured.calendarRefused().body.refusal!;
    const blockedAnswer = deleteCaptured.calendarRemoveDependentsBlocked().body.refusal!;
    setup({
      refusal: calendar,
      operation: { op: "delete_calendar", args: { calendar_id: "cal_main" } },
      blocked: ["remove_dependents"],
      attempt: {
        onReference: "remove_dependents",
        rebindMap: null,
        status: 422,
        reason: blockedAnswer.reason,
        message: blockedAnswer.message,
        path: null,
      },
    });
    expect(screen.getByTestId("delete-remove-dependents")).toBeDisabled();
    expect(screen.getByTestId("delete-remove-dependents")).toHaveAttribute("data-blocked", "true");
    expect(screen.getByTestId("delete-cascade")).toBeEnabled();
    expect(screen.getByTestId("delete-attempt-message")).toHaveTextContent(
      "cannot settle 1 reference(s)",
    );
    // The draft has no other calendar: the picker says so, and typing stays possible.
    expect(options(screen.getByTestId("delete-rebind-target"))).toEqual([
      "no other target in the draft",
    ]);
    expect(screen.getByTestId("delete-rebind-map")).toBeInTheDocument();
  });

  it("offers only the paths the refusal and the catalog both name", () => {
    const withdrawn = deleteCaptured.calendarRemoveDependentsBlocked().body.refusal!;
    const { unmount } = setup({ refusal: withdrawn });
    expect(screen.queryByTestId("delete-remove-dependents")).toBeNull();
    expect(screen.getByTestId("delete-cascade")).toBeInTheDocument();
    expect(screen.getByTestId("delete-rebind")).toBeInTheDocument();
    expect(screen.getByTestId("delete-cancel")).toBeInTheDocument();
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
