/* The kit catalogue (spec 97 §Kits, §Editor UI; ADR-0012 decision 21;
 * acceptance criterion 18): Inspect shows the catalogue; applying a kit
 * remains an Edit action.
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { KitMenu } from "../components/KitMenu";
import type { Catalog, CatalogEntry } from "../lib/editorTypes";
import { captured } from "./editorHarness";
import kitCatalog from "./fixtures/kitCatalog.json";

/** The kits the running service registers (`GET /session/{id}/operations`). */
const SERVICE_KITS = (kitCatalog as unknown as { kits: CatalogEntry[] }).kits;

/** Kit entries in the shape `OperationSpec.to_catalog()` gives a kit. Written
 *  by hand: the catalogue reads only this shape, whatever kits the service
 *  registers. */
function kitEntry(extra: Partial<CatalogEntry> & { name: string }): CatalogEntry {
  return {
    group: "kits",
    summary: "",
    kit: true,
    arguments: { type: "object", properties: {}, required: [], additionalProperties: false },
    required_companions: [],
    validation_codes: [],
    shape: null,
    authors: null,
    ...extra,
  };
}

const KITS: CatalogEntry[] = [
  kitEntry({
    name: "kit_custodian_bank",
    summary: "Create a bank that holds deposits.",
    shape: "Custodian bank",
    authors: "Vendor, CustodianProduct, custodian profile, cash opening and role bindings",
    arguments: {
      type: "object",
      properties: {
        label: { type: "string", description: "Label of the bank" },
        vendor_id: { type: "string", description: "Id of the new vendor" },
        cash_opening_amount: { anyOf: [{ type: "number" }], description: "Opening cash" },
      },
      required: ["vendor_id", "cash_opening_amount"],
      additionalProperties: false,
    },
    required_companions: ["a deposit opening for every banked holder"],
    validation_codes: ["E_CUSTODIAN_CASH_MISSING", "E_CUSTODIAN_CASH_SHORT"],
  }),
  kitEntry({
    name: "kit_prepaid_issuer",
    summary: "Create a prepaid card issuer.",
    shape: "Prepaid issuer",
    authors: "Vendor, prepaid product, issuer profile, funding rail and correspondent bindings",
  }),
  kitEntry({
    name: "kit_unnamed_shape",
    summary: "A kit the catalog gives no shape for.",
  }),
];

function catalogWith(kits: CatalogEntry[]): Catalog {
  return { ...captured.catalog().body, kits };
}

describe("KitMenu (criterion 18)", () => {
  it("in Inspect shows the catalogue: every kit with its name, shape and what it authors", () => {
    const onOpen = vi.fn();
    render(<KitMenu catalog={catalogWith(KITS)} mode="inspect" onOpenOperation={onOpen} />);
    expect(screen.getByTestId("kit-catalogue")).toHaveAttribute("data-mode", "inspect");
    const items = screen.getAllByTestId("kit-item");
    expect(items.map((i) => i.getAttribute("data-kit"))).toEqual(KITS.map((k) => k.name));

    const bank = items[0];
    expect(within(bank).getByTestId("kit-shape")).toHaveTextContent("Custodian bank");
    expect(within(bank).getByTestId("kit-name")).toHaveTextContent("kit_custodian_bank");
    expect(within(bank).getByTestId("kit-authors")).toHaveTextContent(
      "Vendor, CustodianProduct, custodian profile, cash opening and role bindings",
    );
    expect(within(bank).getByTestId("kit-summary")).toHaveTextContent("Create a bank that holds deposits.");
    expect(within(items[1]).getByTestId("kit-shape")).toHaveTextContent("Prepaid issuer");
    expect(within(items[1]).getByTestId("kit-shape")).toBeVisible();

    // No apply control in Inspect, and the hint says where applying lives.
    expect(screen.queryByTestId("kit-apply")).toBeNull();
    expect(document.querySelectorAll("[data-testid='kit-catalogue'] button")).toHaveLength(0);
    expect(screen.getByTestId("kit-hint")).toHaveTextContent("Switch to Edit to apply a kit");
    expect(onOpen).not.toHaveBeenCalled();
  });

  it("in Edit lists the same catalogue and each kit has Apply, which opens its form", async () => {
    const user = userEvent.setup();
    const onOpen = vi.fn();
    render(<KitMenu catalog={catalogWith(KITS)} mode="edit" onOpenOperation={onOpen} />);
    const items = screen.getAllByTestId("kit-item");
    expect(items).toHaveLength(KITS.length);
    expect(within(items[0]).getByTestId("kit-shape")).toHaveTextContent("Custodian bank");
    expect(within(items[0]).getByTestId("kit-authors")).toBeInTheDocument();
    const apply = screen.getAllByTestId("kit-apply");
    expect(apply.map((b) => b.getAttribute("data-kit"))).toEqual(KITS.map((k) => k.name));
    expect(apply[1]).toBeEnabled();
    await user.click(apply[1]);
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(onOpen).toHaveBeenCalledWith("kit_prepaid_issuer");
    expect(screen.getByTestId("kit-hint")).not.toHaveTextContent("Switch to Edit");
  });

  it("switching the mode adds and removes Apply, never the catalogue", () => {
    const { rerender } = render(
      <KitMenu catalog={catalogWith(KITS)} mode="inspect" onOpenOperation={vi.fn()} />,
    );
    expect(screen.getAllByTestId("kit-item")).toHaveLength(KITS.length);
    expect(screen.queryAllByTestId("kit-apply")).toHaveLength(0);
    rerender(<KitMenu catalog={catalogWith(KITS)} mode="edit" onOpenOperation={vi.fn()} />);
    expect(screen.getAllByTestId("kit-item")).toHaveLength(KITS.length);
    expect(screen.getAllByTestId("kit-apply")).toHaveLength(KITS.length);
  });

  it("names what a kit asks for: its arguments, the required ones first, and the codes it satisfies", () => {
    render(<KitMenu catalog={catalogWith(KITS)} mode="inspect" onOpenOperation={vi.fn()} />);
    const bank = screen.getAllByTestId("kit-item")[0];
    const needs = within(bank).getByTestId("kit-needs");
    expect(needs.tagName).toBe("DETAILS");
    expect(needs).not.toHaveAttribute("open");
    expect(needs).toHaveTextContent("2 required of 3");
    const args = within(needs).getAllByTestId("kit-argument");
    expect(args.map((a) => [a.querySelector("code")!.textContent, a.getAttribute("data-required")])).toEqual([
      ["vendor_id", "true"],
      ["cash_opening_amount", "true"],
      ["label", "false"],
    ]);
    expect(args[0]).toHaveTextContent("Id of the new vendor");
    expect(within(needs).getByTestId("kit-companions")).toHaveTextContent(
      "a deposit opening for every banked holder",
    );
    expect(within(needs).getByTestId("kit-codes")).toHaveTextContent(
      "E_CUSTODIAN_CASH_MISSING, E_CUSTODIAN_CASH_SHORT",
    );
    // The longer text of a kit is in the same folded block.
    expect(within(needs).getByTestId("kit-summary")).toHaveTextContent("Create a bank that holds deposits.");
    expect(within(needs).getByTestId("kit-summary")).not.toBeVisible();
    // A kit that declares nothing at all has no such block.
    const { unmount } = render(
      <KitMenu
        catalog={catalogWith([kitEntry({ name: "kit_bare", shape: "Bare", authors: "Nothing" })])}
        mode="inspect"
        onOpenOperation={vi.fn()}
      />,
    );
    const bare = screen.getAllByTestId("kit-item").find((i) => i.getAttribute("data-kit") === "kit_bare")!;
    expect(within(bare).queryByTestId("kit-needs")).toBeNull();
    unmount();
  });

  it("a kit without a shape or an authors text is still listed, by its name", () => {
    render(<KitMenu catalog={catalogWith(KITS)} mode="inspect" onOpenOperation={vi.fn()} />);
    const item = screen.getAllByTestId("kit-item")[2];
    expect(within(item).getByTestId("kit-shape")).toHaveTextContent("kit_unnamed_shape");
    expect(within(item).queryByTestId("kit-authors")).toBeNull();
    expect(within(item).getByTestId("kit-summary")).toHaveTextContent("A kit the catalog gives no shape for.");
  });

  it("says so when there is no catalog or the catalog has no kits", () => {
    const { rerender } = render(<KitMenu catalog={null} mode="edit" onOpenOperation={vi.fn()} />);
    expect(screen.getByTestId("kit-menu-empty")).toBeInTheDocument();
    rerender(<KitMenu catalog={catalogWith([])} mode="inspect" onOpenOperation={vi.fn()} />);
    expect(screen.getByTestId("kit-menu-empty")).toBeInTheDocument();
    expect(screen.queryByTestId("kit-item")).toBeNull();
  });
});

describe("KitMenu on the catalogue of the service", () => {
  it("the captured entries have the shape the catalogue reads", () => {
    expect(SERVICE_KITS.length).toBeGreaterThan(0);
    for (const kit of SERVICE_KITS) {
      expect(kit.kit).toBe(true);
      expect(kit.group).toBe("kits");
      expect(typeof kit.shape).toBe("string");
      expect(typeof kit.authors).toBe("string");
      expect(kit.arguments.type).toBe("object");
    }
  });

  it("Inspect lists every kit of the service by shape, name and what it authors, without Apply", () => {
    render(<KitMenu catalog={catalogWith(SERVICE_KITS)} mode="inspect" onOpenOperation={vi.fn()} />);
    const items = screen.getAllByTestId("kit-item");
    expect(items.map((i) => i.getAttribute("data-kit"))).toEqual(SERVICE_KITS.map((k) => k.name));
    items.forEach((item, idx) => {
      const kit = SERVICE_KITS[idx];
      expect(within(item).getByTestId("kit-shape")).toHaveTextContent(kit.shape as string);
      expect(within(item).getByTestId("kit-name")).toHaveTextContent(kit.name);
      expect(within(item).getByTestId("kit-authors").textContent).toContain(kit.authors as string);
      // Every argument the kit declares is named, the required ones marked.
      const args = within(item).getAllByTestId("kit-argument");
      expect(args).toHaveLength(Object.keys(kit.arguments.properties).length);
      expect(args.filter((a) => a.getAttribute("data-required") === "true")).toHaveLength(
        kit.arguments.required.length,
      );
    });
    expect(screen.queryByTestId("kit-apply")).toBeNull();
  });

  it("names the money facts a kit always requires, at any depth of its arguments", () => {
    render(<KitMenu catalog={catalogWith(SERVICE_KITS)} mode="inspect" onOpenOperation={() => {}} />);
    const factsOf = (name: string) => {
      const item = screen.getAllByTestId("kit-item").find((el) => el.getAttribute("data-kit") === name)!;
      return within(item)
        .queryAllByTestId("kit-money-fact")
        .map((el) => el.getAttribute("data-path"));
    };
    expect(factsOf("kit_four_party_card_path")).toContain("scheme.settlement_opening_amount");
    expect(factsOf("kit_prepaid_issuer")).toEqual(
      expect.arrayContaining([
        "customer_funds_cash_opening_amount",
        "settlement_claim_opening_amount",
        "fee_claim_opening_amount",
      ]),
    );
    // A fact required only in some cases is not listed as always required.
    expect(factsOf("kit_path_sink")).not.toContain("receipt_opening_amount");
  });

  it("Edit opens the form of the kit that was applied, by the name the catalog gives", async () => {
    const user = userEvent.setup();
    const onOpen = vi.fn();
    render(<KitMenu catalog={catalogWith(SERVICE_KITS)} mode="edit" onOpenOperation={onOpen} />);
    const apply = screen.getAllByTestId("kit-apply");
    expect(apply).toHaveLength(SERVICE_KITS.length);
    for (const [idx, button] of apply.entries()) {
      await user.click(button);
      expect(onOpen).toHaveBeenLastCalledWith(SERVICE_KITS[idx].name);
    }
    expect(onOpen).toHaveBeenCalledTimes(SERVICE_KITS.length);
  });
});
