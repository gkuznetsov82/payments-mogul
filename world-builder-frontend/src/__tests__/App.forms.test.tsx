/* The generated forms on the page (spec 97 §Editor UI, ADR-0012 decision 26):
 * every surface that opens an operation or a kit opens the generated form,
 * and a preview that is refused because the kit needs an argument puts the
 * form back on that argument, with the candidates the refusal lists.
 *
 * The service is a mocked `fetch`. The catalog is the one the running service
 * publishes (fixtures/kitCatalog.json); the refusals are its own answers
 * (fixtures/kitRefusals.json, scripts/capture-fixtures.mjs).
 */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "../App";
import type { OperationCall, RefusalBody } from "../lib/editorTypes";
import { captured, fakeService, type Captured, type RecordedCall } from "./editorHarness";
import kitRefusals from "./fixtures/kitRefusals.json";
import { capturedCatalog, capturedReferences, control, jsonInputs, pick } from "./formHarness";
import { openView, pasteYaml, setMode } from "./viewHarness";

afterEach(() => {
  vi.restoreAllMocks();
});

// A test of this file is a whole page flow: the page, a session, a kit form
// filled control by control, and one or two previews. The longest takes about
// 4.5 s on an idle machine, so the default limit of 5 s fails it on a busy one.
vi.setConfig({ testTimeout: 20_000 });

const refusals = kitRefusals as unknown as {
  role: string;
  candidates: { operations: OperationCall[]; status: number; body: RefusalBody };
  chosen: { operations: OperationCall[]; status: number; valid: boolean };
  money_facts: { operations: OperationCall[]; status: number; body: RefusalBody };
};
const copy = <T,>(value: T): T => JSON.parse(JSON.stringify(value)) as T;

const references = capturedReferences();
const BANK = references.product.find((p) => p.product_class === "CustodianProduct")!;
const RAIL_ID = refusals.candidates.operations[0].args.funding_rail_product as { product_id: string };
const RAIL = references.product.find((p) => p.id === RAIL_ID.product_id)!;
const ROLE_PATH = `instrument_roles.${refusals.role}`;
const CANDIDATES = (refusals.candidates.body.refusal!.details.candidates as Record<string, unknown[]>)[ROLE_PATH];

type User = ReturnType<typeof userEvent.setup>;

/** The service as the page sees it: the published catalog, and a preview
 *  that answers the issuer kit as the running service did. */
function service(preview?: (operations: OperationCall[]) => Captured | undefined) {
  return fakeService({
    preview,
    extra: (call: RecordedCall) =>
      call.method === "GET" && /^\/session\/[^/]+\/operations$/.test(call.path)
        ? { status: 200, body: capturedCatalog() }
        : undefined,
  });
}

/** What the running service answers the issuer kit: it asks for the selector
 *  of the role while none is given, for the openings while they are missing,
 *  and previews the batch otherwise. */
function issuerKit(operations: OperationCall[]): Captured | undefined {
  const args = operations[0]?.args ?? {};
  if (operations[0]?.op !== "kit_prepaid_issuer") return undefined;
  const roles = args.instrument_roles as Record<string, unknown> | undefined;
  if (!roles || !(refusals.role in roles)) {
    return { status: refusals.candidates.status, body: copy(refusals.candidates.body) };
  }
  if (args.settlement_claim_opening_amount === undefined) {
    return { status: refusals.money_facts.status, body: copy(refusals.money_facts.body) };
  }
  return captured.previewVendor();
}

async function openWorld(preview?: (operations: OperationCall[]) => Captured | undefined) {
  const fake = service(preview);
  const user = userEvent.setup();
  render(<App />);
  pasteYaml("config_version: v0\n# the service is mocked\n");
  await waitFor(() => expect(screen.getByTestId("btn-open-text")).toBeEnabled());
  await user.click(screen.getByTestId("btn-open-text"));
  await screen.findByTestId("session-status");
  await waitFor(() => expect(fake.callsTo("GET", "/operations")).toHaveLength(1));
  setMode("edit");
  return { fake, user };
}

/** Choose a kit on Kits: its form opens in that view. */
async function openKit(user: User, kit: string) {
  openView("kits");
  const apply = (await screen.findAllByTestId("kit-apply")).find((b) => b.getAttribute("data-kit") === kit)!;
  await user.click(apply);
  const form = await screen.findByTestId("operation-form");
  expect(form).toHaveAttribute("data-op", kit);
  return form;
}

/** The issuer kit, filled through its controls: the unused ids, the rail and
 *  the correspondent from their pickers, the three openings when asked. */
async function fillIssuer(user: User, openings: boolean) {
  await user.click(screen.getByTestId("suggest-vendor_id"));
  await user.click(screen.getByTestId("suggest-product_id"));
  await user.click(screen.getByTestId("suggest-pipeline_profile_id"));
  await pick(user, "funding_rail_product.product_id", RAIL.id);
  await user.click(screen.getByRole("button", { name: "Add correspondent_product" }));
  await pick(user, "correspondent_product.product_id", BANK.id);
  if (openings) await fillOpenings(user);
}

async function fillOpenings(user: User) {
  await user.type(control("customer_funds_cash_opening_amount"), "0");
  await user.type(control("settlement_claim_opening_amount"), "0");
  await user.type(control("fee_claim_opening_amount"), "0");
}

const ISSUER_ARGS = {
  vendor_id: "vendor_1",
  product_id: "prod_1",
  pipeline_profile_id: "profile_1",
  funding_rail_product: { vendor_id: RAIL.vendor, product_id: RAIL.id },
  correspondent_product: { vendor_id: BANK.vendor, product_id: BANK.id },
};
const OPENINGS = {
  customer_funds_cash_opening_amount: 0,
  settlement_claim_opening_amount: 0,
  fee_claim_opening_amount: 0,
};

describe("a kit that asks the author to choose among candidates", () => {
  it("the captured refusal is the service's: it lists two selectors for a role routes read", () => {
    expect(refusals.candidates.status).toBe(422);
    expect(refusals.candidates.body.refusal?.reason).toBe("missing_argument");
    expect(refusals.candidates.body.refusal?.details.missing).toEqual([ROLE_PATH]);
    expect(CANDIDATES.length).toBeGreaterThanOrEqual(2);
    // The same kit previews once one of them is given.
    expect(refusals.chosen.status).toBe(200);
    expect(refusals.chosen.valid).toBe(true);
    expect((refusals.chosen.operations[0].args.instrument_roles as Record<string, unknown>)[refusals.role]).toEqual(
      CANDIDATES[0],
    );
  });

  it("puts the form back on the field, offers the candidates, and sends the choice on the next preview", async () => {
    const { fake, user } = await openWorld(issuerKit);
    await openKit(user, "kit_prepaid_issuer");
    await fillIssuer(user, true);
    await user.click(screen.getByTestId("operation-form-submit"));

    // The refusal is the form's: no preview dialog, the form is still open.
    const refusal = await screen.findByTestId("operation-form-refusal");
    expect(refusal).toHaveAttribute("data-reason", "missing_argument");
    expect(screen.getByTestId("operation-form-refusal-message")).toHaveTextContent(ROLE_PATH);
    expect(screen.queryByTestId("preview-dialog")).toBeNull();
    expect(fake.callsTo("POST", "/preview")).toHaveLength(1);
    expect(fake.callsTo("POST", "/preview")[0].body).toEqual({
      operations: [{ op: "kit_prepaid_issuer", args: { ...ISSUER_ARGS, ...OPENINGS } }],
    });
    // What the author typed is kept.
    expect(control("vendor_id")).toHaveValue("vendor_1");
    expect(control("funding_rail_product.product_id")).toHaveValue(RAIL.id);
    expect(control("fee_claim_opening_amount")).toHaveValue("0");

    // The map got the row of the role the kit asks about, with its candidates.
    expect(screen.getByRole("group", { name: "instrument_roles" })).toHaveAttribute("data-count", "1");
    expect(screen.getByLabelText("instrument_roles key 1")).toHaveValue(refusals.role);
    const offered = within(screen.getByRole("group", { name: `Candidates for ${ROLE_PATH}` })).getAllByRole(
      "button",
    );
    expect(offered).toHaveLength(CANDIDATES.length);
    expect(offered.map((b) => b.getAttribute("aria-pressed"))).toEqual(CANDIDATES.map(() => "false"));

    await user.click(offered[1]);
    const second = CANDIDATES[1] as { product_id: string; agent_id?: string };
    expect(screen.getByLabelText(`${ROLE_PATH} selector kind`)).toHaveValue("product");
    expect(control(`${ROLE_PATH}.product_id`)).toHaveValue(second.product_id);
    expect(offered[1]).toHaveAttribute("aria-pressed", "true");
    // The author may change the choice before previewing again.
    await user.click(offered[0]);
    expect(offered[0]).toHaveAttribute("aria-pressed", "true");

    await user.click(screen.getByTestId("operation-form-submit"));
    await screen.findByTestId("preview-dialog");
    expect(screen.queryByTestId("operation-form")).toBeNull();
    expect(fake.callsTo("POST", "/preview")).toHaveLength(2);
    expect(fake.callsTo("POST", "/preview")[1].body).toEqual({
      operations: [
        {
          op: "kit_prepaid_issuer",
          args: { ...ISSUER_ARGS, ...OPENINGS, instrument_roles: { [refusals.role]: CANDIDATES[0] } },
        },
      ],
    });
    // Nothing was applied by any of it.
    expect(fake.callsTo("POST", "/apply")).toHaveLength(0);
  });

  it("Cancel on the form after a refusal leaves no preview open", async () => {
    const { user } = await openWorld(issuerKit);
    await openKit(user, "kit_prepaid_issuer");
    await fillIssuer(user, true);
    await user.click(screen.getByTestId("operation-form-submit"));
    await screen.findByTestId("operation-form-refusal");
    await user.click(screen.getByTestId("operation-form-cancel"));
    expect(screen.queryByTestId("operation-form")).toBeNull();
    expect(screen.queryByTestId("preview-dialog")).toBeNull();
  });
});

describe("a kit that is refused for a missing money fact", () => {
  it("is marked before submit, is sent all the same, and the form takes the refusal back on the facts", async () => {
    const preview = (operations: OperationCall[]) => {
      const args = operations[0].args;
      // The role is given here, so the kit gets as far as its money facts.
      return issuerKit([{ ...operations[0], args: { ...args, instrument_roles: { [refusals.role]: CANDIDATES[0] } } }]);
    };
    const { fake, user } = await openWorld(preview);
    await openKit(user, "kit_prepaid_issuer");
    await fillIssuer(user, false);

    // Marked before the author submits.
    for (const path of Object.keys(OPENINGS)) {
      expect(screen.getByTestId(`field-${path}`)).toHaveAttribute("data-required-by", "money-fact");
    }
    expect(screen.getByTestId("operation-form-warnings")).toHaveAttribute("role", "status");

    await user.click(screen.getByTestId("operation-form-submit"));
    // The marks did not hold the preview back: the kit made the refusal.
    const refusal = await screen.findByTestId("operation-form-refusal");
    expect(refusal).toHaveAttribute("data-reason", "missing_money_fact");
    expect(fake.callsTo("POST", "/preview")).toHaveLength(1);
    expect(fake.callsTo("POST", "/preview")[0].body.operations[0].args).toEqual(ISSUER_ARGS);
    expect(screen.queryByTestId("preview-dialog")).toBeNull();
    const facts = refusals.money_facts.body.refusal!.details.facts as string[];
    Object.keys(OPENINGS).forEach((path, i) => {
      expect(screen.getByTestId(`asked-${path}`)).toHaveTextContent(`Not given: ${facts[i]}`);
    });
    expect(screen.getByTestId("operation-form-warnings")).toHaveAttribute("role", "alert");
    expect(control("customer_funds_cash_opening_amount")).toHaveFocus();

    await fillOpenings(user);
    expect(screen.queryByTestId("operation-form-warnings")).toBeNull();
    await user.click(screen.getByTestId("operation-form-submit"));
    await screen.findByTestId("preview-dialog");
    expect(fake.callsTo("POST", "/preview")[1].body.operations[0].args).toEqual({ ...ISSUER_ARGS, ...OPENINGS });
  });
});

describe("a queued kit that asks the author to choose among candidates", () => {
  /** The running service's answers to the issuer kit, wherever the kit is in
   *  the batch: its refusal names the kit's place (`refusal.index`). */
  function batched(operations: OperationCall[]): Captured | undefined {
    const at = operations.findIndex((call) => call.op === "kit_prepaid_issuer");
    if (at < 0) return undefined;
    const answer = issuerKit([operations[at]]);
    if (!answer || answer.status !== 422) return answer;
    const body = copy(answer.body) as RefusalBody;
    body.refusal!.index = at;
    return { status: answer.status, body };
  }

  async function queue(user: User, op: string) {
    openView("world");
    await user.type(screen.getByTestId("operations-filter"), op);
    await user.click(screen.getAllByTestId("operation-item").find((b) => b.getAttribute("data-op") === op)!);
    await screen.findByTestId("operation-form");
    await user.click(screen.getByTestId("operation-form-add-to-batch"));
    await user.clear(screen.getByTestId("operations-filter"));
  }

  const trayOps = () => screen.queryAllByTestId("batch-item").map((item) => item.getAttribute("data-op"));
  const NO_ARGS = { op: "create_pipeline", args: {} };
  const ISSUER = { op: "kit_prepaid_issuer", args: { ...ISSUER_ARGS, ...OPENINGS } };

  it("the refusal of the batch preview opens the kit's form on the field, with the candidates, and the choice goes back into the batch", async () => {
    const { fake, user } = await openWorld(batched);
    await queue(user, "create_pipeline");
    await openKit(user, "kit_prepaid_issuer");
    await fillIssuer(user, true);
    await user.click(screen.getByTestId("operation-form-add-to-batch"));
    expect(trayOps()).toEqual(["create_pipeline", "kit_prepaid_issuer"]);
    expect(screen.queryByTestId("operation-form")).toBeNull();

    await user.click(screen.getByTestId("batch-preview"));
    // The refusal names an argument of the second queued operation: its form
    // opens on that field. It is not left in a dialog that can only be closed.
    const form = await screen.findByTestId("operation-form");
    expect(form).toHaveAttribute("data-op", "kit_prepaid_issuer");
    expect(screen.queryByTestId("preview-dialog")).toBeNull();
    expect(screen.getByTestId("operation-form-dialog")).toHaveAttribute(
      "aria-label",
      "Operation 2 of the batch (2)",
    );
    expect(screen.getByTestId("operation-form-refusal")).toHaveAttribute("data-reason", "missing_argument");
    expect(fake.callsTo("POST", "/preview")).toHaveLength(1);
    expect(fake.callsTo("POST", "/preview")[0].body).toEqual({ operations: [NO_ARGS, ISSUER] });
    // The form holds what was queued.
    expect(control("vendor_id")).toHaveValue("vendor_1");
    expect(control("correspondent_product.product_id")).toHaveValue(BANK.id);
    expect(control("fee_claim_opening_amount")).toHaveValue("0");
    // The candidates of the batch are buttons.
    const offered = within(screen.getByRole("group", { name: `Candidates for ${ROLE_PATH}` })).getAllByRole(
      "button",
    );
    expect(offered).toHaveLength(CANDIDATES.length);
    await user.click(offered[1]);

    // The form of a queued operation previews the batch it is part of.
    const submit = screen.getByTestId("operation-form-submit");
    expect(submit).toHaveTextContent("Preview batch (2)");
    expect(screen.getByTestId("operation-form-add-to-batch")).toHaveTextContent("Update in batch");
    await user.click(submit);
    await screen.findByTestId("preview-dialog");
    expect(screen.queryByTestId("operation-form")).toBeNull();
    const chosen = {
      op: "kit_prepaid_issuer",
      args: { ...ISSUER.args, instrument_roles: { [refusals.role]: CANDIDATES[1] } },
    };
    expect(fake.callsTo("POST", "/preview")).toHaveLength(2);
    expect(fake.callsTo("POST", "/preview")[1].body).toEqual({ operations: [NO_ARGS, chosen] });

    // The tray keeps the choice: the preview is cancelled and asked for again.
    await user.click(screen.getByTestId("preview-cancel"));
    expect(trayOps()).toEqual(["create_pipeline", "kit_prepaid_issuer"]);
    await user.click(screen.getByTestId("batch-preview"));
    await screen.findByTestId("preview-dialog");
    expect(fake.callsTo("POST", "/preview")[2].body).toEqual({ operations: [NO_ARGS, chosen] });
    expect(fake.callsTo("POST", "/apply")).toHaveLength(0);
  });

  it("a queued operation is opened again from the tray and written back to its place", async () => {
    const { fake, user } = await openWorld(batched);
    await openKit(user, "kit_prepaid_issuer");
    await fillIssuer(user, true);
    await user.click(screen.getByTestId("operation-form-add-to-batch"));
    await queue(user, "create_pipeline");
    expect(trayOps()).toEqual(["kit_prepaid_issuer", "create_pipeline"]);

    await user.click(within(screen.getAllByTestId("batch-item")[0]).getByTestId("batch-item-edit"));
    const form = await screen.findByTestId("operation-form");
    expect(form).toHaveAttribute("data-op", "kit_prepaid_issuer");
    expect(screen.getByTestId("operation-form-dialog")).toHaveAttribute(
      "aria-label",
      "Operation 1 of the batch (2)",
    );
    expect(screen.queryByTestId("operation-form-refusal")).toBeNull();
    expect(control("vendor_id")).toHaveValue("vendor_1");
    await user.type(control("vendor_label"), "Lark");
    await user.click(screen.getByTestId("operation-form-add-to-batch"));
    // Same place, same count: the operation was replaced, not added.
    expect(screen.queryByTestId("operation-form")).toBeNull();
    expect(trayOps()).toEqual(["kit_prepaid_issuer", "create_pipeline"]);
    expect(fake.callsTo("POST", "/preview")).toHaveLength(0);

    // Cancel on the form of a queued operation changes nothing.
    await user.click(within(screen.getAllByTestId("batch-item")[0]).getByTestId("batch-item-edit"));
    await user.type(await screen.findByLabelText("product_label"), "dropped");
    await user.click(screen.getByTestId("operation-form-cancel"));

    await user.click(screen.getByTestId("batch-preview"));
    await screen.findByTestId("operation-form-refusal");
    expect(fake.callsTo("POST", "/preview")[0].body).toEqual({
      operations: [{ op: "kit_prepaid_issuer", args: { ...ISSUER.args, vendor_label: "Lark" } }, NO_ARGS],
    });
    // The refusal names the first operation this time.
    expect(screen.getByTestId("operation-form-dialog")).toHaveAttribute(
      "aria-label",
      "Operation 1 of the batch (2)",
    );
    expect(control("vendor_label")).toHaveValue("Lark");
  });

  it("a form does not offer an unused id that a queued operation already names", async () => {
    const { user } = await openWorld(batched);
    await openKit(user, "kit_prepaid_issuer");
    await fillIssuer(user, true);
    await user.click(screen.getByTestId("operation-form-add-to-batch"));
    // The queued kit took vendor_1, prod_1 and profile_1.
    await openKit(user, "kit_funding_rail");
    expect(screen.getByTestId("suggest-vendor_id")).toHaveTextContent("unused id: vendor_2");
    expect(screen.getByTestId("suggest-product_id")).toHaveTextContent("unused id: prod_2");
    expect(screen.getByTestId("suggest-pipeline_profile_id")).toHaveTextContent("unused id: profile_2");
    await user.click(screen.getByTestId("operation-form-cancel"));
    // The queued operation's own form is not told its own ids are taken.
    await user.click(within(screen.getByTestId("batch-item")).getByTestId("batch-item-edit"));
    await screen.findByTestId("operation-form");
    await user.clear(control("vendor_id"));
    expect(screen.getByTestId("suggest-vendor_id")).toHaveTextContent("unused id: vendor_1");
  });

  it("a refusal about the batch as a whole stays in the preview dialog", async () => {
    const { user } = await openWorld(() => captured.previewRefusedMissingField());
    await queue(user, "create_pipeline");
    await queue(user, "create_pipeline");
    await user.click(screen.getByTestId("batch-preview"));
    await screen.findByTestId("preview-refusal");
    expect(screen.queryByTestId("operation-form")).toBeNull();
    expect(trayOps()).toEqual(["create_pipeline", "create_pipeline"]);
  });

  it("the kit form is part of the Kits view, and its actions stay under its fields", async () => {
    const { user } = await openWorld(batched);
    const form = await openKit(user, "kit_prepaid_issuer");
    // Chosen on Kits, the form opens in that view: no dialog.
    expect(screen.queryByTestId("operation-form-dialog")).toBeNull();
    expect(form).toHaveAttribute("data-presentation", "inline");
    expect(screen.getByTestId("kit-form").contains(form)).toBe(true);
    expect(screen.getByTestId("kit-form")).toHaveAttribute("data-kit", "kit_prepaid_issuer");
    const region = screen.getByTestId("operation-form-scroll");
    expect(region.contains(screen.getByTestId("operation-form-submit"))).toBe(false);
    expect(region.contains(control("fee_claim_opening_amount"))).toBe(true);
  });

  it("the form's dialog leaves the scrolling to the form: its actions stay under the fields", async () => {
    // The form of a queued operation is a dialog, whichever view is open.
    const { user } = await openWorld(batched);
    await openKit(user, "kit_prepaid_issuer");
    await fillIssuer(user, true);
    await user.click(screen.getByTestId("operation-form-add-to-batch"));
    await user.click(within(screen.getByTestId("batch-item")).getByTestId("batch-item-edit"));
    await screen.findByTestId("operation-form");
    const dialog = screen.getByTestId("operation-form-dialog");
    expect(screen.getByTestId("operation-form")).toHaveAttribute("data-presentation", "dialog");
    const body = dialog.querySelector(".wb-modal-body")!;
    expect(body).toHaveClass("wb-modal-body-fill");
    const region = screen.getByTestId("operation-form-scroll");
    expect(region.contains(screen.getByTestId("operation-form-submit"))).toBe(false);
    expect(region.contains(control("fee_claim_opening_amount"))).toBe(true);
    // The dialog has the focus, not the page behind it.
    expect(dialog.contains(document.activeElement)).toBe(true);
  });
});

describe("any other refusal stays the preview dialog's", () => {
  it("is shown there, and Edit arguments brings the form back with the field the refusal names", async () => {
    const { fake, user } = await openWorld(() => captured.previewRefusedMissingField());
    openView("graph");
    await user.click(
      screen.getAllByTestId("graph-action").find((b) => b.getAttribute("data-op") === "create_vendor")!,
    );
    await screen.findByTestId("operation-form");
    await user.type(control("vendor_id"), "vendor_9");
    await user.type(control("vendor_label"), "Ninth");
    await user.type(control("product.product_id"), "prod_9");
    await user.type(control("product.product_label"), "Ninth product");
    await user.selectOptions(control("product.product_class"), "GenericProduct");
    await user.click(screen.getByTestId("operation-form-submit"));

    const refusal = await screen.findByTestId("preview-refusal");
    expect(refusal).toHaveAttribute("data-reason", "missing_required_field");
    expect(screen.queryByTestId("operation-form")).toBeNull();
    expect(fake.callsTo("POST", "/preview")).toHaveLength(1);

    await user.click(screen.getByTestId("preview-edit"));
    expect(screen.queryByTestId("preview-dialog")).toBeNull();
    await screen.findByTestId("operation-form");
    expect(control("product.product_id")).toHaveValue("prod_9");
    expect(control("product.product_class")).toHaveValue("GenericProduct");
    // The form says what was refused.
    expect(screen.getByTestId("operation-form-refusal")).toHaveAttribute("data-reason", "missing_required_field");
  });
});

describe("every surface opens the generated form", () => {
  function expectGenerated(op: string) {
    const form = screen.getByTestId("operation-form");
    expect(form).toHaveAttribute("data-op", op);
    expect(jsonInputs()).toHaveLength(0);
    expect(form.querySelectorAll(".wb-field-opaque")).toHaveLength(0);
    return form;
  }

  it("the graph actions: add vendor, add product, add Pop, connect links, bind a role", async () => {
    const { user } = await openWorld();
    openView("graph");
    const action = (op: string) =>
      screen.getAllByTestId("graph-action").find((b) => b.getAttribute("data-op") === op)!;
    const instruments = references.product.filter((p) => p.instrument === true).map((p) => p.id);

    await user.click(action("create_vendor"));
    await screen.findByTestId("operation-form");
    expectGenerated("create_vendor");
    // The nested product is a group of fields, its class a select.
    expect(screen.getByRole("group", { name: "product" })).toHaveAttribute("data-kind", "group");
    expect(control("product.product_class").tagName).toBe("SELECT");
    await user.click(screen.getByTestId("operation-form-cancel"));

    await user.click(action("create_product"));
    await screen.findByTestId("operation-form");
    expectGenerated("create_product");
    expect(control("vendor_id")).toHaveAttribute("role", "combobox");
    await user.click(screen.getByTestId("operation-form-cancel"));

    await user.click(action("create_pop"));
    await screen.findByTestId("operation-form");
    expectGenerated("create_pop");
    expect(screen.getByRole("group", { name: "spending_needs" })).toHaveAttribute("data-kind", "rows");
    await user.click(screen.getByTestId("operation-form-cancel"));

    await user.click(action("create_product_link"));
    await screen.findByTestId("operation-form");
    expectGenerated("create_product_link");
    await user.click(control("product_id"));
    expect(
      within(screen.getByRole("listbox", { name: "Entries for product_id" }))
        .getAllByRole("option")
        .map((o) => o.getAttribute("data-value")),
    ).toEqual(instruments);
    await user.click(screen.getByTestId("operation-form-cancel"));

    await user.click(action("create_channel_link"));
    await screen.findByTestId("operation-form");
    expectGenerated("create_channel_link");
    await user.click(screen.getByTestId("operation-form-cancel"));

    await user.click(action("set_role_binding"));
    await screen.findByTestId("operation-form");
    expectGenerated("set_role_binding");
    expect(screen.getByLabelText("selector selector kind").tagName).toBe("SELECT");
  });

  it("the operations menu and the kit menu", async () => {
    const { user } = await openWorld();
    const filter = await screen.findByTestId("operations-filter");
    await user.type(filter, "add_asset_transfer");
    await user.click(
      screen.getAllByTestId("operation-item").find((b) => b.getAttribute("data-op") === "add_asset_transfer")!,
    );
    await screen.findByTestId("operation-form");
    expectGenerated("add_asset_transfer");
    // Each side is a choice between a container and a claim, and says which
    // side it is.
    expect(screen.getByLabelText("source: container / claim").tagName).toBe("SELECT");
    expect(screen.getByLabelText("destination: container / claim").tagName).toBe("SELECT");
    expect(screen.queryByLabelText("container / claim")).toBeNull();
    await user.click(screen.getByTestId("operation-form-cancel"));

    for (const kit of capturedCatalog().kits) {
      await openKit(user, kit.name);
      expectGenerated(kit.name);
      await user.click(screen.getByTestId("operation-form-cancel"));
    }
  });
});
