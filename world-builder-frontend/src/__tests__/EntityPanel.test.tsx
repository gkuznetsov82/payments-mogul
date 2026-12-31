/* The structured details pane (spec 97 §Editor UI; ADR-0012 decision 21;
 * acceptance criterion 17): labeled fields of the selected entity, read-only
 * in Inspect and a form in Edit, with the raw analysis payload collapsed.
 */

import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { EntityPanel, readForm, type EntityPanelProps } from "../components/EntityPanel";
import {
  fieldContext,
  fieldText,
  initialDraft,
  inputKind,
  isMoneyObject,
  jsonText,
  readDraft,
  refText,
  structuredInitial,
} from "../components/EntityFields";
import type {
  Catalog,
  CatalogEntry,
  InspectField,
  InspectPayload,
  RefusalBody,
  SessionState,
} from "../lib/editorTypes";
import { FieldFocusProvider, type FieldFocus } from "../lib/fieldFocus";
import { readField, type FormReport } from "../lib/formState";
import { inspectPath } from "../lib/inspectApi";
import { captured, installFetch, respond, type Captured, type RecordedCall } from "./editorHarness";
import { capturedCatalog } from "./formHarness";
import inspectCaptured from "./fixtures/inspectCaptured.json";
import kitCatalog from "./fixtures/kitCatalog.json";
import {
  contract,
  feePayload,
  linkPayload,
  popPayload,
  productPayload,
  profilePayload,
} from "./fixtures/inspectContract";

const PRODUCT_NODE = "product:vendor_alpha/prod_prepaid_alpha";

/** The catalog of the running service (fixtures/kitCatalog.json). */
const CATALOG: Catalog = capturedCatalog();

/** A control of a structured field, by the path of its argument. */
function part(fieldKey: string, path: string, root: HTMLElement = document.body): HTMLElement {
  return within(within(root).getByTestId(`entity-input-${fieldKey}`)).getByLabelText(path);
}

/** An answer of the running service (fixtures/inspectCaptured.json, written
 *  by scripts/capture-fixtures.mjs), copied. The tests on these answers read
 *  ids, labels and titles from the answer itself: a capture from a service
 *  that words a label differently, or from a world with other ids, must not
 *  need a change here. */
function service(name: string): Captured<InspectPayload> {
  const entry = (inspectCaptured as unknown as Record<string, Captured<InspectPayload>>)[name];
  if (!entry || typeof entry !== "object") throw new Error(`no captured inspect answer '${name}'`);
  return JSON.parse(JSON.stringify({ status: entry.status, body: entry.body })) as Captured<InspectPayload>;
}

/** A refusal of the running service's inspect route, copied. */
function serviceRefusal(name: string): Captured<RefusalBody> {
  return service(name) as unknown as Captured<RefusalBody>;
}

/** The names of the captured answers that are labeled fields (status 200). */
const CAPTURED_PAYLOADS = Object.entries(inspectCaptured as unknown as Record<string, unknown>)
  .filter(([, entry]) => typeof entry === "object" && entry !== null && (entry as Captured).status === 200)
  .map(([name]) => name);

/** Every field of a payload: those of its sections and those of its rows. */
function allFields(payload: InspectPayload): InspectField[] {
  return payload.sections.flatMap((section) => [
    ...section.fields,
    ...(section.rows ?? []).flatMap((row) => row.fields),
  ]);
}

function session(revision?: number): SessionState {
  const state = captured.openValid().body;
  return revision === undefined ? state : { ...state, revision };
}

const isInspect = (call: RecordedCall) => /^\/session\/[^/]+\/inspect\?/.test(call.path);

/** A service whose inspect route answers `answer` for every selection. */
function inspectAnswers(answer: Captured | ((call: RecordedCall) => Captured | undefined)) {
  return installFetch((call) => {
    if (!isInspect(call)) return undefined;
    return typeof answer === "function" ? answer(call) : answer;
  });
}

function renderPanel(props: Partial<EntityPanelProps> = {}) {
  const onPreview = vi.fn();
  const onOpenOperation = vi.fn();
  const all: EntityPanelProps = {
    session: session(),
    mode: "inspect",
    nodeId: PRODUCT_NODE,
    onPreview,
    onOpenOperation,
    // The page always hands the pane the catalog of the session: the shapes
    // of the structured fields are read from it.
    catalog: CATALOG,
    ...props,
  };
  const view = render(<EntityPanel {...all} />);
  return {
    ...view,
    onPreview,
    onOpenOperation,
    rerenderWith: (next: Partial<EntityPanelProps>) =>
      view.rerender(<EntityPanel {...all} {...next} />),
  };
}

const fieldsByKey = (root: HTMLElement = document.body) =>
  within(root)
    .getAllByTestId("entity-field")
    .map((el) => el.getAttribute("data-key"));

function fieldEl(key: string, root: HTMLElement = document.body): HTMLElement {
  const found = within(root)
    .getAllByTestId("entity-field")
    .find((el) => el.getAttribute("data-key") === key);
  if (!found) throw new Error(`no field '${key}'`);
  return found;
}

function sectionEl(title: string): HTMLElement {
  const found = screen
    .getAllByTestId("entity-section")
    .find((el) => el.getAttribute("data-title") === title);
  if (!found) throw new Error(`no section '${title}'`);
  return found;
}

/** The shown rows of the section of a captured payload whose rows carry the
 *  field `key`, with the rows of the payload. The section is found by what
 *  its rows hold, not by its title. */
function rowsWithField(payload: InspectPayload, key: string) {
  const index = payload.sections.findIndex((section) =>
    (section.rows ?? []).some((row) => row.fields.some((field) => field.key === key)),
  );
  if (index < 0) throw new Error(`no section of the payload has rows with a field '${key}'`);
  return {
    rows: payload.sections[index].rows ?? [],
    shown: within(screen.getAllByTestId("entity-section")[index]).getAllByTestId("entity-row"),
  };
}

/** The arguments of an edit hint that address the entity: all but `drop`. */
function idArgs(field: InspectField, ...drop: string[]): Record<string, unknown> {
  const args = { ...(field.edit?.args ?? {}) };
  for (const key of drop) delete args[key];
  return args;
}

const inputs = () =>
  document.querySelectorAll("[data-testid='entity-panel'] input, [data-testid='entity-panel'] select, [data-testid='entity-panel'] textarea");

describe("EntityPanel in Inspect (criterion 17)", () => {
  it("shows labeled fields for a product, read-only, with the raw payload collapsed", async () => {
    const { calls } = inspectAnswers({ status: 200, body: contract(productPayload) });
    renderPanel();
    const header = await screen.findByTestId("entity-header");
    expect(calls.map((c) => c.path)).toEqual([
      `/session/${session().session_id}/inspect?node_id=product%3Avendor_alpha%2Fprod_prepaid_alpha`,
    ]);
    // Header: kind, title and id.
    expect(within(header).getByTestId("entity-kind")).toHaveTextContent("Product");
    expect(within(header).getByTestId("entity-title")).toHaveTextContent("Alpha Prepaid Card");
    expect(within(header).getByTestId("entity-id")).toHaveTextContent("prod_prepaid_alpha");

    // Every field of the payload is a labeled value.
    const product = sectionEl("Product");
    expect(fieldsByKey(product)).toEqual(productPayload.sections[0].fields.map((f) => f.key));
    const label = fieldEl("product_label", product);
    expect(within(label).getByTestId("entity-field-label")).toHaveTextContent("Label");
    expect(within(label).getByTestId("entity-field-value")).toHaveTextContent("Alpha Prepaid Card");
    expect(within(fieldEl("product_class", product)).getByTestId("entity-field-value")).toHaveTextContent(
      "RetailPayment-Card-Prepaid",
    );
    // An object is shown key by key, not as JSON.
    const friction = within(fieldEl("onboarding_friction", product)).getByTestId("entity-field-value");
    expect(friction.textContent).toContain("min");
    expect(friction.textContent).toContain("0.1");
    expect(friction.textContent).not.toContain("{");

    // Inspect is read-only: no input, no action.
    expect(inputs()).toHaveLength(0);
    expect(screen.queryByTestId("entity-action")).toBeNull();
    expect(screen.queryByTestId("entity-preview")).toBeNull();

    // The raw payload is there, collapsed, and is not the main content.
    const raw = screen.getByTestId("entity-raw");
    expect(raw.tagName).toBe("DETAILS");
    expect(raw).not.toHaveAttribute("open");
    expect(within(raw).getByText("Raw analysis payload")).toBeInTheDocument();
    expect(screen.getByTestId("entity-raw-json")).not.toBeVisible();
    expect(screen.getByTestId("entity-raw-json").textContent).toContain('"product_class"');
    expect(sectionEl("Product").textContent).not.toContain('"product_class"');
    expect(label).toBeVisible();
  });

  it("names the kit party shape of the entity", async () => {
    inspectAnswers({ status: 200, body: contract(productPayload) });
    renderPanel();
    const shape = await screen.findByTestId("entity-shape");
    expect(shape).toHaveTextContent("Prepaid issuer · kit_prepaid_issuer");
    expect(shape).toHaveAttribute("title", productPayload.shape!.why);
    expect(shape).toHaveAttribute("data-kit", "kit_prepaid_issuer");
  });

  it("shows no shape when the entity has none", async () => {
    inspectAnswers({ status: 200, body: contract(feePayload) });
    renderPanel({ nodeId: feePayload.node_id });
    await screen.findByTestId("entity-header");
    expect(screen.queryByTestId("entity-shape")).toBeNull();
  });

  it("shows a Pop: fields by type, and needs and links as labeled rows", async () => {
    inspectAnswers({ status: 200, body: contract(popPayload) });
    renderPanel({ nodeId: "pop:pop_main" });
    await screen.findByTestId("entity-header");
    expect(screen.getByTestId("entity-kind")).toHaveTextContent("Pop");
    const pop = sectionEl("Pop");
    const value = (key: string, root: HTMLElement) =>
      within(fieldEl(key, root)).getByTestId("entity-field-value");
    expect(value("pop_count", pop)).toHaveTextContent("10000");
    // Money: amount and currency; a scalar amount as it is authored.
    expect(value("daily_transact_amount", pop)).toHaveTextContent("22.5 USD");
    expect(value("daily_income", sectionEl("Own funds"))).toHaveTextContent("30");
    // A field that is not authored.
    expect(value("region_id", pop)).toHaveTextContent("—");
    // The help of a field is on its label.
    expect(within(fieldEl("daily_onboard", pop)).getByTestId("entity-field-label")).toHaveAttribute(
      "title",
      "Share of the Pop that applies each tick, between 0 and 1.",
    );

    const needs = within(sectionEl("Spending needs")).getAllByTestId("entity-row");
    expect(needs).toHaveLength(4);
    expect(needs[0]).toHaveTextContent("domestic / grocery / in_person");
    expect(within(fieldEl("share", needs[0])).getByTestId("entity-field-label")).toHaveTextContent("Share");
    expect(within(fieldEl("avg_ticket", needs[0])).getByTestId("entity-field-value")).toHaveTextContent(
      "18 USD",
    );
    const links = within(sectionEl("Product links")).getAllByTestId("entity-row");
    expect(links.map((r) => r.getAttribute("data-node-id"))).toEqual([
      "product:vendor_alpha/prod_prepaid_alpha",
      "product:vendor_beta/prod_prepaid_beta",
    ]);
    // A boolean reads yes / no.
    expect(within(fieldEl("known", links[0])).getByTestId("entity-field-value")).toHaveTextContent("yes");
    expect(inputs()).toHaveLength(0);
    expect(screen.queryByTestId("entity-action")).toBeNull();
  });

  it("shows a fee: parties, price and terms as labeled fields", async () => {
    inspectAnswers({ status: 200, body: contract(feePayload) });
    renderPanel({ nodeId: feePayload.node_id });
    await screen.findByTestId("entity-header");
    expect(screen.getByTestId("entity-kind")).toHaveTextContent("Fee");
    expect(screen.getAllByTestId("entity-section").map((s) => s.getAttribute("data-title"))).toEqual(
      feePayload.sections.map((s) => s.title),
    );
    expect(within(fieldEl("amount_percentage", sectionEl("Price"))).getByTestId("entity-field-value")).toHaveTextContent(
      "0.0015",
    );
    expect(within(fieldEl("trigger_ids", sectionEl("Fee"))).getByTestId("entity-field-value")).toHaveTextContent(
      "Purchase-Clearing-Scheme",
    );
    expect(
      within(fieldEl("settlement_value_date_policy", sectionEl("Payment terms"))).getByTestId(
        "entity-field-label",
      ),
    ).toHaveTextContent("Settlement date");
    expect(within(fieldEl("non_payable_statement", sectionEl("Fee"))).getByTestId("entity-field-value")).toHaveTextContent(
      "no",
    );
    expect(within(sectionEl("Non-payment sequence")).getAllByTestId("entity-row")).toHaveLength(2);
    expect(inputs()).toHaveLength(0);
    expect(screen.getByTestId("entity-raw")).not.toHaveAttribute("open");
  });

  it("shows a profile: its rules as rows that name their graph node", async () => {
    inspectAnswers({ status: 200, body: contract(profilePayload) });
    const onSelectNode = vi.fn();
    const user = userEvent.setup();
    renderPanel({ nodeId: profilePayload.node_id, onSelectNode });
    await screen.findByTestId("entity-header");
    expect(screen.getByTestId("entity-kind")).toHaveTextContent("Pipeline profile");
    expect(within(fieldEl("bound_products", sectionEl("Profile"))).getByTestId("entity-field-value")).toHaveTextContent(
      "vendor_scheme/prod_scheme_access",
    );
    const fees = within(sectionEl("Fees")).getAllByTestId("entity-row");
    expect(fees).toHaveLength(1);
    expect(within(fieldEl("amount_percentage", fees[0])).getByTestId("entity-field-label")).toHaveTextContent(
      "Percentage of amount",
    );
    // A row with a node id selects that node.
    await user.click(within(fees[0]).getByTestId("entity-row-link"));
    expect(onSelectNode).toHaveBeenCalledWith("pv:scheme_access_pipeline:fee:fee_scheme_access");
    expect(inputs()).toHaveLength(0);
  });

  it("a row is plain text when the pane has no way to select a node", async () => {
    inspectAnswers({ status: 200, body: contract(profilePayload) });
    renderPanel({ nodeId: profilePayload.node_id });
    await screen.findByTestId("entity-header");
    expect(screen.queryByTestId("entity-row-link")).toBeNull();
    expect(screen.getAllByTestId("entity-row-title")[0]).toHaveTextContent("Purchase-Clearing-Scheme");
  });

  it("says a section is empty instead of leaving it blank", async () => {
    inspectAnswers({ status: 200, body: contract(productPayload) });
    renderPanel();
    await screen.findByTestId("entity-header");
    expect(sectionEl("Deposit openings")).toHaveTextContent("None authored.");
  });
});

describe("EntityPanel in Edit", () => {
  it("is a form: an input only for a field with an edit hint, of the right kind", async () => {
    inspectAnswers({ status: 200, body: contract(productPayload) });
    renderPanel({ mode: "edit" });
    await screen.findByTestId("entity-header");
    const product = sectionEl("Product");
    // Read-only fields stay text.
    for (const key of ["product_id", "vendor_id", "product_class"]) {
      const el = fieldEl(key, product);
      expect(el).toHaveAttribute("data-editable", "false");
      expect(el.querySelector("input, select, textarea")).toBeNull();
    }
    expect(screen.queryByTestId("entity-input-product_id")).toBeNull();
    // Editable fields are inputs of the declared type.
    const label = screen.getByTestId("entity-input-product_label") as HTMLInputElement;
    expect(label.tagName).toBe("INPUT");
    expect(label.type).toBe("text");
    expect(label.value).toBe("Alpha Prepaid Card");
    const container = screen.getByTestId("entity-input-balance_container_ref") as HTMLSelectElement;
    expect(container.tagName).toBe("SELECT");
    expect([...container.options].map((o) => o.textContent)).toEqual([
      "customer_funds_container",
      "settlement_funds_container",
    ]);
    expect(container.selectedOptions[0].textContent).toBe("customer_funds_container");
    // An object is the generated controls of its argument, not a JSON box
    // (ADR-0012 decision 26: structured at every depth).
    const friction = screen.getByTestId("entity-input-onboarding_friction");
    expect(friction).toHaveAttribute("data-control", "structured");
    expect(friction.querySelector("textarea")).toBeNull();
    expect(fieldEl("onboarding_friction")).toHaveAttribute("data-input", "structured");
    const min = part("onboarding_friction", "onboarding_friction.min") as HTMLInputElement;
    const max = part("onboarding_friction", "onboarding_friction.max") as HTMLInputElement;
    // A number is typed in a text box with a decimal keypad: what is typed
    // is what the pane holds, so text that is no number can be reported.
    expect([min.type, min.getAttribute("inputmode"), min.value]).toEqual(["text", "decimal", "0.1"]);
    expect([max.type, max.getAttribute("inputmode"), max.value]).toEqual(["text", "decimal", "0.25"]);
    // An authored group is not taken away in the pane.
    expect(within(friction).queryByRole("button", { name: "Remove onboarding_friction" })).toBeNull();
    const opening = screen.getByTestId("entity-input-opening_amount") as HTMLInputElement;
    expect([opening.type, opening.getAttribute("inputmode")]).toEqual(["text", "decimal"]);
    expect(opening.value).toBe("0");
    expect((screen.getByTestId("entity-input-opening_amount-currency") as HTMLInputElement).value).toBe("USD");
    // Nothing is changed yet.
    expect(screen.getByTestId("entity-preview")).toBeDisabled();
    expect(screen.getByTestId("entity-reset")).toBeDisabled();
    expect(screen.getByTestId("entity-raw")).not.toHaveAttribute("open");
  });

  it("number, integer and checkbox inputs for a Pop and its links", async () => {
    inspectAnswers({ status: 200, body: contract(popPayload) });
    renderPanel({ mode: "edit", nodeId: "pop:pop_main" });
    await screen.findByTestId("entity-header");
    const count = screen.getByTestId("entity-input-pop_count") as HTMLInputElement;
    expect([count.type, count.getAttribute("inputmode")]).toEqual(["text", "numeric"]);
    const onboard = screen.getByTestId("entity-input-daily_onboard") as HTMLInputElement;
    expect([onboard.type, onboard.getAttribute("inputmode")]).toEqual(["text", "decimal"]);
    // A field that is text has no keypad hint.
    expect(screen.getByTestId("entity-input-pop_label")).not.toHaveAttribute("inputmode");
    const known = screen.getAllByTestId("entity-input-known") as HTMLInputElement[];
    expect(known).toHaveLength(2);
    expect(known[0].type).toBe("checkbox");
    expect(known[0].checked).toBe(true);
    // An unauthored ref offers "not set" and the options.
    const region = screen.getByTestId("entity-input-region_id") as HTMLSelectElement;
    expect([...region.options].map((o) => o.textContent)).toEqual([
      "— not set —",
      "region_home",
      "region_abroad",
    ]);
    // The custodian has no edit hint.
    expect(fieldEl("custodian_product", sectionEl("Own funds")).querySelector("textarea")).toBeNull();
  });

  it("two changed fields of one operation preview as one operation with both arguments", async () => {
    const user = userEvent.setup();
    inspectAnswers({ status: 200, body: contract(productPayload) });
    const { onPreview } = renderPanel({ mode: "edit" });
    await screen.findByTestId("entity-header");
    const label = screen.getByTestId("entity-input-product_label");
    await user.clear(label);
    await user.type(label, "Alpha Card");
    await user.selectOptions(screen.getByTestId("entity-input-balance_container_ref"), "settlement_funds_container");

    // Changed fields are marked.
    const product = sectionEl("Product");
    expect(fieldEl("product_label", product)).toHaveAttribute("data-changed", "true");
    expect(fieldEl("balance_container_ref", product)).toHaveAttribute("data-changed", "true");
    expect(fieldEl("onboarding_friction", product)).toHaveAttribute("data-changed", "false");
    expect(within(fieldEl("product_label", product)).getByTestId("entity-field-was")).toHaveTextContent(
      "was Alpha Prepaid Card",
    );
    expect(screen.getByTestId("entity-batch-summary")).toHaveTextContent("1 operation: update_product");

    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenCalledTimes(1);
    expect(onPreview).toHaveBeenCalledWith([
      {
        op: "update_product",
        args: {
          vendor_id: "vendor_alpha",
          product_id: "prod_prepaid_alpha",
          product_label: "Alpha Card",
          balance_container_ref: "settlement_funds_container",
        },
      },
    ]);
  });

  it("fields of two operations preview as two operations, in the order of the pane", async () => {
    const user = userEvent.setup();
    inspectAnswers({ status: 200, body: contract(productPayload) });
    const { onPreview } = renderPanel({ mode: "edit" });
    await screen.findByTestId("entity-header");
    const amount = screen.getByTestId("entity-input-opening_amount");
    await user.clear(amount);
    await user.type(amount, "2500");
    await user.selectOptions(screen.getByTestId("entity-input-pipeline_profile_id"), "funding_rail_pipeline");
    const label = screen.getByTestId("entity-input-product_label");
    await user.clear(label);
    await user.type(label, "Alpha Card");
    expect(screen.getByTestId("entity-preview")).toHaveTextContent("Preview changes (3)");
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenCalledWith([
      {
        op: "update_product",
        args: { vendor_id: "vendor_alpha", product_id: "prod_prepaid_alpha", product_label: "Alpha Card" },
      },
      {
        op: "bind_pipeline_profile",
        args: {
          vendor_id: "vendor_alpha",
          product_id: "prod_prepaid_alpha",
          pipeline_profile_id: "funding_rail_pipeline",
        },
      },
      {
        op: "set_container_opening",
        args: {
          vendor_id: "vendor_alpha",
          product_id: "prod_prepaid_alpha",
          container_ref: "customer_funds_cash_container",
          opening_amount: { amount: 2500, currency: "USD" },
        },
      },
    ]);
  });

  it("the same operation on two rows is two operations: the id arguments differ", async () => {
    const user = userEvent.setup();
    inspectAnswers({ status: 200, body: contract(popPayload) });
    const { onPreview } = renderPanel({ mode: "edit", nodeId: "pop:pop_main" });
    await screen.findByTestId("entity-header");
    const [alpha, beta] = within(sectionEl("Product links")).getAllByTestId("entity-row");
    await user.click(within(alpha).getByTestId("entity-input-known"));
    const loads = within(alpha).getByTestId("entity-input-loads_per_month");
    await user.clear(loads);
    await user.type(loads, "4");
    const onboarded = within(beta).getByTestId("entity-input-onboarded_count");
    await user.clear(onboarded);
    await user.type(onboarded, "250");
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenCalledWith([
      {
        op: "update_product_link",
        args: {
          pop_id: "pop_main",
          vendor_id: "vendor_alpha",
          product_id: "prod_prepaid_alpha",
          known: false,
          loads_per_month: 4,
        },
      },
      {
        op: "update_product_link",
        args: {
          pop_id: "pop_main",
          vendor_id: "vendor_beta",
          product_id: "prod_prepaid_beta",
          onboarded_count: 250,
        },
      },
    ]);
  });

  it("Enter in a field previews the form", async () => {
    const user = userEvent.setup();
    inspectAnswers({ status: 200, body: contract(feePayload) });
    const { onPreview } = renderPanel({ mode: "edit", nodeId: feePayload.node_id });
    await screen.findByTestId("entity-header");
    const pct = screen.getByTestId("entity-input-amount_percentage");
    await user.clear(pct);
    await user.type(pct, "0.002{Enter}");
    expect(onPreview).toHaveBeenCalledWith([
      {
        op: "set_fee_price",
        args: {
          pipeline_profile_id: "scheme_access_pipeline",
          fee_id: "fee_scheme_access",
          amount_percentage: 0.002,
        },
      },
    ]);
  });

  it("Reset discards the edits", async () => {
    const user = userEvent.setup();
    inspectAnswers({ status: 200, body: contract(productPayload) });
    const { onPreview } = renderPanel({ mode: "edit" });
    await screen.findByTestId("entity-header");
    const label = screen.getByTestId("entity-input-product_label") as HTMLInputElement;
    await user.clear(label);
    await user.type(label, "Other");
    expect(screen.getByTestId("entity-preview")).toBeEnabled();
    await user.click(screen.getByTestId("entity-reset"));
    expect((screen.getByTestId("entity-input-product_label") as HTMLInputElement).value).toBe(
      "Alpha Prepaid Card",
    );
    expect(fieldEl("product_label")).toHaveAttribute("data-changed", "false");
    expect(screen.getByTestId("entity-preview")).toBeDisabled();
    expect(screen.getByTestId("entity-batch-summary")).toHaveTextContent("No changes");
    expect(onPreview).not.toHaveBeenCalled();
  });

  it("typing a value back is not a change", async () => {
    const user = userEvent.setup();
    inspectAnswers({ status: 200, body: contract(productPayload) });
    renderPanel({ mode: "edit" });
    await screen.findByTestId("entity-header");
    const label = screen.getByTestId("entity-input-product_label");
    await user.type(label, "x");
    expect(screen.getByTestId("entity-preview")).toBeEnabled();
    await user.type(label, "{Backspace}");
    expect(fieldEl("product_label")).toHaveAttribute("data-changed", "false");
    expect(screen.getByTestId("entity-preview")).toBeDisabled();
  });

  it("text that cannot be read as the field's type stops the preview and says why", async () => {
    const user = userEvent.setup();
    inspectAnswers({ status: 200, body: contract(productPayload) });
    const { onPreview } = renderPanel({ mode: "edit" });
    await screen.findByTestId("entity-header");
    // A group with one of its required parts emptied cannot be read.
    const min = part("onboarding_friction", "onboarding_friction.min");
    const max = part("onboarding_friction", "onboarding_friction.max");
    await user.clear(min);
    const el = fieldEl("onboarding_friction");
    expect(within(el).getByTestId("entity-field-error")).toHaveTextContent("onboarding_friction.min: required");
    expect(within(el).getByTestId("arg-error-onboarding_friction.min")).toHaveTextContent("required");
    expect(screen.getByTestId("entity-preview")).toBeDisabled();
    expect(screen.getByTestId("entity-batch-summary")).toHaveTextContent("1 field cannot be read");
    // An emptied field is not sent as a value.
    const label = screen.getByTestId("entity-input-product_label");
    await user.clear(label);
    expect(within(fieldEl("product_label")).getByTestId("entity-field-error")).toHaveTextContent(
      "An empty field is not sent",
    );
    await user.type(min, "0.2");
    await user.clear(max);
    await user.type(max, "0.3");
    expect(within(el).queryByTestId("entity-field-error")).toBeNull();
    expect(el).toHaveAttribute("data-changed", "true");
    await user.type(label, "Alpha Card");
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenCalledWith([
      {
        op: "update_product",
        args: {
          vendor_id: "vendor_alpha",
          product_id: "prod_prepaid_alpha",
          product_label: "Alpha Card",
          onboarding_friction: { min: 0.2, max: 0.3 },
        },
      },
    ]);
  });

  it("text in a number box that is no number is reported, also for a value that is not authored", async () => {
    // What is typed in a number box is what the pane holds: `5e` is not read
    // as an empty box, so the field is not silently left out of the batch.
    const user = userEvent.setup();
    const answer = service("fee");
    const fields = allFields(answer.body);
    const percentage = fields.find((f) => f.key === "amount_percentage" && f.edit?.op === "set_fee_price")!;
    const due = fields.find((f) => f.key === "payment_due_date_offset_days")!;
    expect(percentage.value).toBeNull();
    inspectAnswers(answer);
    const { onPreview } = renderPanel({ mode: "edit", nodeId: answer.body.node_id });
    await screen.findByTestId("entity-header");
    const price = sectionEl("Price");
    const box = within(price).getByTestId("entity-input-amount_percentage") as HTMLInputElement;
    await user.type(box, "5e");
    expect(box.value).toBe("5e");
    const el = fieldEl("amount_percentage", price);
    expect(within(el).getByTestId("entity-field-error")).toHaveTextContent("Not a number.");
    expect(screen.getByTestId("entity-batch-summary")).toHaveTextContent("1 field cannot be read");
    expect(screen.getByTestId("entity-preview")).toBeDisabled();
    // Another field changed beside it: the preview still waits for the slip.
    const days = screen.getByTestId("entity-input-payment_due_date_offset_days");
    await user.clear(days);
    await user.type(days, "9");
    expect(screen.getByTestId("entity-batch-summary")).toHaveTextContent("1 field cannot be read");
    expect(screen.getByTestId("entity-preview")).toBeDisabled();
    expect(onPreview).not.toHaveBeenCalled();
    // The same slip on an authored whole number names the cause, not "empty".
    await user.type(days, "-");
    expect(within(fieldEl("payment_due_date_offset_days")).getByTestId("entity-field-error")).toHaveTextContent(
      "Not a number.",
    );
    await user.type(days, "{Backspace}");
    // Completed, the number is read and both fields are previewed.
    await user.type(box, "-2");
    expect(within(el).queryByTestId("entity-field-error")).toBeNull();
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenCalledWith([
      { op: "set_fee_price", args: { ...percentage.edit!.args, amount_percentage: 0.05 } },
      { op: "set_payment_terms", args: { ...due.edit!.args, payment_due_date_offset_days: 9 } },
    ]);
  });

  it("text that is no number in an optional part of a structured row is reported, and the row is not sent without it", async () => {
    const user = userEvent.setup();
    const answer = service("profile");
    const field = allFields(answer.body).find((f) => f.key === "destinations")!;
    const authored = field.value as Record<string, unknown>[];
    expect(authored[0].value_date_offset_days).toBe(0);
    inspectAnswers(answer);
    const { onPreview } = renderPanel({ mode: "edit", nodeId: answer.body.node_id });
    await screen.findByTestId("entity-header");
    const block = screen.getAllByTestId("entity-input-destinations")[0];
    const holder = block.closest<HTMLElement>("[data-testid='entity-field']")!;
    const offset = within(block).getByLabelText("destinations.0.value_date_offset_days") as HTMLInputElement;
    expect([offset.type, offset.getAttribute("inputmode")]).toEqual(["text", "numeric"]);
    await user.clear(offset);
    await user.type(offset, "3-");
    expect(offset.value).toBe("3-");
    expect(within(holder).getByTestId("entity-field-error")).toHaveTextContent(
      "destinations.0.value_date_offset_days: not a number",
    );
    expect(within(holder).getByTestId("arg-error-destinations.0.value_date_offset_days")).toHaveTextContent(
      "not a number",
    );
    expect(holder).toHaveAttribute("data-changed", "false");
    expect(screen.getByTestId("entity-batch-summary")).toHaveTextContent("1 field cannot be read");
    expect(screen.getByTestId("entity-preview")).toBeDisabled();
    await user.type(offset, "{Backspace}");
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenCalledWith([
      {
        op: field.edit!.op,
        args: { ...field.edit!.args, destinations: [{ ...authored[0], value_date_offset_days: 3 }, ...authored.slice(1)] },
      },
    ]);
  });

  it("a price the catalog takes as an object alone is sent as {amount} when no currency is given, never as a bare number", async () => {
    const user = userEvent.setup();
    const answer = service("fee");
    const cost = allFields(answer.body).find((f) => f.key === "count_cost")!;
    expect(cost.value).toEqual({ amount: 0.5, currency: "USD" });
    // The argument is the object alone: the catalog's shape is a group.
    expect(CATALOG.operations.find((e) => e.name === cost.edit!.op)!.arguments.properties.count_cost.type).toBe(
      "object",
    );
    inspectAnswers(answer);
    const { onPreview } = renderPanel({ mode: "edit", nodeId: answer.body.node_id });
    await screen.findByTestId("entity-header");
    const amount = screen.getByTestId("entity-input-count_cost");
    const currency = screen.getByTestId("entity-input-count_cost-currency");
    await user.clear(amount);
    await user.type(amount, "0.7");
    await user.clear(currency);
    expect(within(fieldEl("count_cost")).queryByTestId("entity-field-error")).toBeNull();
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenCalledWith([
      { op: "set_fee_price", args: { ...cost.edit!.args, count_cost: { amount: 0.7 } } },
    ]);
  });

  describe("a reference with nothing to choose from", () => {
    /** The captured Pop with its custodian as a world without a custodian
     *  product answers it: no option, and `value` authored or not. */
    function popWithCustodian(value: unknown) {
      const answer = service("pop");
      const field = allFields(answer.body).find((f) => f.key === "custodian_product")!;
      expect(field.type).toBe("ref");
      field.value = value;
      field.options = [];
      return { answer, field };
    }

    it("that is an object in the catalog takes the controls of that object, and sends an object", async () => {
      const user = userEvent.setup();
      const { answer, field } = popWithCustodian(null);
      inspectAnswers(answer);
      const { onPreview } = renderPanel({ mode: "edit", nodeId: answer.body.node_id });
      await screen.findByTestId("entity-header");
      const block = screen.getByTestId("entity-input-custodian_product");
      expect(block).toHaveAttribute("data-control", "structured");
      expect(fieldEl("custodian_product")).toHaveAttribute("data-input", "structured");
      await user.click(within(block).getByRole("button", { name: "Add custodian_product" }));
      const product = within(block).getByLabelText("custodian_product.product_id");
      await user.type(product, "prod_typed");
      await user.keyboard("{Escape}");
      await user.click(screen.getByTestId("entity-preview"));
      expect(onPreview).toHaveBeenCalledWith([
        { op: "set_own_funds", args: { ...field.edit!.args, custodian_product: { product_id: "prod_typed" } } },
      ]);
    });

    it("shows the ids of an authored object that names a missing product, and reads it as unchanged", async () => {
      const { answer } = popWithCustodian({ vendor_id: "vendor_x", product_id: "prod_x" });
      inspectAnswers(answer);
      renderPanel({ mode: "edit", nodeId: answer.body.node_id });
      await screen.findByTestId("entity-header");
      const block = screen.getByTestId("entity-input-custodian_product");
      expect(within(block).getByLabelText("custodian_product.product_id")).toHaveValue("prod_x");
      expect(within(block).getByLabelText("custodian_product.vendor_id")).toHaveValue("vendor_x");
      const values = [...document.querySelectorAll<HTMLInputElement>("[data-testid='entity-panel'] input")].map(
        (input) => input.value,
      );
      expect(values.filter((value) => value.includes("[object"))).toEqual([]);
      expect(fieldEl("custodian_product")).toHaveAttribute("data-changed", "false");
      expect(screen.getByTestId("entity-batch-summary")).toHaveTextContent("No changes");
      expect(screen.getByTestId("entity-preview")).toBeDisabled();
    });

    it("that is one id in the catalog stays a text box; with options it stays a select", async () => {
      const answer = service("pop");
      const fields = allFields(answer.body);
      const region = fields.find((f) => f.key === "region_id")!;
      expect([region.type, region.options, region.edit!.op]).toEqual(["ref", [], "update_pop"]);
      expect(inputKind(region, fieldContext(region, CATALOG))).toBe("text");
      const custodian = fields.find((f) => f.key === "custodian_product")!;
      expect((custodian.options ?? []).length).toBeGreaterThan(0);
      expect(inputKind(custodian, fieldContext(custodian, CATALOG))).toBe("select");
      // Without the catalog nothing says the reference is an object: a text box.
      expect(inputKind({ ...custodian, options: [] }, null)).toBe("text");
      inspectAnswers(answer);
      renderPanel({ mode: "edit", nodeId: answer.body.node_id });
      await screen.findByTestId("entity-header");
      const box = screen.getByTestId("entity-input-region_id") as HTMLInputElement;
      expect([box.tagName, box.type]).toEqual(["INPUT", "text"]);
      expect(screen.getByTestId("entity-input-custodian_product").tagName).toBe("SELECT");
    });
  });

  it("actions open the operation form with the id arguments prefilled", async () => {
    const user = userEvent.setup();
    inspectAnswers({ status: 200, body: contract(productPayload) });
    const { onOpenOperation, onPreview } = renderPanel({ mode: "edit" });
    await screen.findByTestId("entity-header");
    const entity = screen.getByTestId("entity-actions-entity");
    const buttons = within(entity).getAllByTestId("entity-action");
    // Grouped by kind, delete last and styled as danger.
    expect(buttons.map((b) => b.getAttribute("data-op"))).toEqual([
      "create_product_link",
      "rename_product",
      "clone_product",
      "delete_product",
    ]);
    const del = buttons[buttons.length - 1];
    expect(del).toHaveClass("wb-btn-danger");
    expect(buttons[0]).not.toHaveClass("wb-btn-danger");
    await user.click(buttons[1]);
    expect(onOpenOperation).toHaveBeenLastCalledWith("rename_product", {
      vendor_id: "vendor_alpha",
      product_id: "prod_prepaid_alpha",
    });
    await user.click(del);
    expect(onOpenOperation).toHaveBeenLastCalledWith("delete_product", {
      vendor_id: "vendor_alpha",
      product_id: "prod_prepaid_alpha",
    });
    // A row has its own actions.
    const bindings = within(sectionEl("Role bindings")).getAllByTestId("entity-row");
    await user.click(within(bindings[0]).getByTestId("entity-action"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("clear_role_binding", {
      vendor_id: "vendor_alpha",
      product_id: "prod_prepaid_alpha",
      role: "scheme_access_product",
    });
    // An action opens a form; it never previews by itself.
    expect(onPreview).not.toHaveBeenCalled();
  });
});

// Finding entity-pane-first-click-lost: the help line of a field was shown only
// while the field had the focus (`:focus-within` switching `display`). The
// press of a click on "Preview changes" took the focus from the field, the
// line went, the button moved up before the release, and the click was lost.
// The real-browser check of the fix is a pointer press and release on the
// button after typing; here the two causes are pinned: the help is in the
// flow whatever has the focus, and no rule of the pane's stylesheet changes
// the layout with the focus.
describe("entity-pane-first-click-lost: the pane does not move with the focus", () => {
  it("the help of an editable field is shown under it whether or not the field has the focus", async () => {
    const user = userEvent.setup();
    inspectAnswers({ status: 200, body: contract(popPayload) });
    const { onPreview } = renderPanel({ mode: "edit", nodeId: popPayload.node_id });
    await screen.findByTestId("entity-header");
    const withHelp = allFields(popPayload).filter((f) => f.edit !== null && f.help);
    expect(withHelp.length).toBeGreaterThan(0);
    const helps = () => screen.getAllByTestId("entity-field-help").map((el) => el.textContent);
    const before = helps();
    expect(before).toEqual(withHelp.map((f) => f.help));
    // A help line is a part of its field, beside the label and the value.
    for (const el of screen.getAllByTestId("entity-field-help")) {
      expect(el.parentElement).toHaveAttribute("data-testid", "entity-field");
      expect(el).toBeVisible();
    }
    // Typing in a field, and then pressing the button, changes none of them.
    const input = screen.getByTestId("entity-input-daily_onboard");
    await user.clear(input);
    await user.type(input, "0.5");
    expect(input).toHaveFocus();
    expect(helps()).toEqual(before);
    await user.click(screen.getByTestId("entity-preview"));
    expect(input).not.toHaveFocus();
    expect(helps()).toEqual(before);
    expect(onPreview).toHaveBeenCalledTimes(1);
  });

  it("a read-only field has its help on the label only, in Inspect and in Edit", async () => {
    inspectAnswers({ status: 200, body: contract(productPayload) });
    const { rerenderWith } = renderPanel();
    await screen.findByTestId("entity-header");
    expect(screen.queryByTestId("entity-field-help")).toBeNull();
    rerenderWith({ mode: "edit" });
    const readOnly = fieldEl("product_id", sectionEl("Product"));
    expect(within(readOnly).queryByTestId("entity-field-help")).toBeNull();
    expect(within(readOnly).getByTestId("entity-field-label")).toHaveAttribute(
      "title",
      productPayload.sections[0].fields[0].help,
    );
  });

  it("no rule of entityPanel.css changes the size or the place of anything with the focus", async () => {
    // Vitest runs with `css: false`, so the stylesheet is read as text.
    const fs = await import("node:fs/promises");
    const css = (await fs.readFile("src/components/entityPanel.css", "utf-8")).replace(/\/\*[\s\S]*?\*\//g, "");
    // What a focused element may change: how it is painted, never its box.
    const PAINT_ONLY = new Set(["outline", "outline-offset", "outline-color", "border-color", "color", "background", "background-color", "box-shadow"]);
    const focusRules = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)]
      .map(([, selector, body]) => ({ selector: selector.trim(), body }))
      .filter((rule) => /:focus/.test(rule.selector));
    // The pane does mark the focused input.
    expect(focusRules.length).toBeGreaterThan(0);
    for (const rule of focusRules) {
      const properties = rule.body
        .split(";")
        .map((declaration) => declaration.split(":")[0].trim())
        .filter(Boolean);
      for (const property of properties) {
        expect(PAINT_ONLY.has(property), `${rule.selector} sets ${property}`).toBe(true);
      }
    }
  });
});

describe("EntityPanel and the session", () => {
  it("renders nothing without a session, and an empty slot without a selection", () => {
    const { calls } = inspectAnswers({ status: 200, body: contract(productPayload) });
    const { container, rerenderWith } = renderPanel({ session: null });
    expect(container).toBeEmptyDOMElement();
    rerenderWith({ session: session(), nodeId: null });
    const panel = screen.getByTestId("entity-panel");
    expect(panel).toHaveAttribute("data-state", "empty");
    expect(panel).toHaveAttribute("data-mode", "inspect");
    expect(panel).toBeEmptyDOMElement();
    expect(calls).toHaveLength(0);
  });

  it.each([
    ["node_not_found", 404],
    ["document_unparsed", 409],
  ])("the service's %s (%i) falls back to the fields of the analysis node", async (reason, status) => {
    // The refusal as the service answers it (fixtures/inspectCaptured.json).
    const answer = serviceRefusal(reason);
    expect(answer.status).toBe(status);
    expect(answer.body.reason).toBe(reason);
    expect(typeof answer.body.message).toBe("string");
    inspectAnswers(answer as Captured);
    renderPanel({ mode: "edit" });
    const note = await screen.findByTestId("entity-fallback");
    expect(note).toHaveAttribute("data-status", String(status));
    // A node the draft lacks is said in the pane's own words; any other
    // refusal is reported with the message of the service.
    expect(note).toHaveTextContent(
      status === 404 ? "no labeled fields for this selection" : (answer.body.message as string),
    );
    // The viewer's own fields of the node, labeled and read-only.
    const node = session().analysis.graph.nodes.find((n) => n.id === PRODUCT_NODE)!;
    expect(screen.getByTestId("entity-title")).toHaveTextContent(node.label);
    expect(screen.getByTestId("entity-kind")).toHaveTextContent("Product");
    expect(fieldsByKey()).toEqual(Object.keys(node.attrs));
    expect(within(fieldEl("product_class")).getByTestId("entity-field-label")).toHaveTextContent(
      "Product class",
    );
    expect(within(fieldEl("product_class")).getByTestId("entity-field-value")).toHaveTextContent(
      String(node.attrs.product_class),
    );
    expect(inputs()).toHaveLength(0);
    expect(screen.queryByTestId("entity-preview")).toBeNull();
    expect(screen.getByTestId("entity-raw")).not.toHaveAttribute("open");
    expect(screen.getByTestId("entity-panel")).toHaveAttribute("data-state", "fallback");
  });

  // Finding dead-scaffolding-left: the pane had wording for "a service without
  // inspect (501)", which no service answers. The inspect route is part of
  // the service; a status the pane has no case for is reported like any
  // other failure, with what the service said.
  it.each([500, 501, 503])(
    "dead-scaffolding-left: a %i has no wording of its own, the pane reports the service's message",
    async (status) => {
      inspectAnswers({ status, body: { ok: false, reason: "internal_error", message: "the service failed" } });
      renderPanel({ mode: "edit" });
      const note = await screen.findByTestId("entity-fallback");
      expect(note).toHaveAttribute("data-status", String(status));
      expect(note).toHaveTextContent("Labeled fields could not be read: the service failed");
      expect(note).not.toHaveTextContent(/does not answer|yet/);
      expect(screen.getByTestId("entity-panel")).toHaveAttribute("data-state", "fallback");
    },
  );

  it("does not crash on a network failure, an answer that is not JSON, or a node the graph lacks", async () => {
    globalThis.fetch = vi.fn(() => Promise.reject(new Error("connection refused"))) as typeof fetch;
    const { rerenderWith } = renderPanel();
    expect(await screen.findByTestId("entity-fallback")).toHaveTextContent("connection refused");

    globalThis.fetch = vi.fn(() => Promise.resolve(respond(200, "<html>"))) as typeof fetch;
    rerenderWith({ nodeId: "vendor:vendor_alpha" });
    await waitFor(() =>
      expect(screen.getByTestId("entity-fallback")).toHaveTextContent("without labeled fields"),
    );

    inspectAnswers({ status: 404, body: { detail: "Not Found" } });
    rerenderWith({ nodeId: "pv:gone:intent:Spend" });
    await waitFor(() =>
      expect(screen.getByTestId("entity-id")).toHaveTextContent("pv:gone:intent:Spend"),
    );
    expect(await screen.findByTestId("entity-fallback")).toHaveAttribute("data-status", "404");
    expect(screen.queryByTestId("entity-section")).toBeNull();
  });

  // A pipeline supernode (a collapsed profile of the aggregate Pipeline view)
  // is a node the page makes: the service does not know its id, and answered
  // every click on one with a 404.
  describe("a pipeline supernode is never asked for by its own id", () => {
    const PROFILE_NODE = profilePayload.node_id;
    const SUPER_NODE = `pv_super:${profilePayload.id}`;

    /** The session with the profile of `profilePayload` in its topology graph. */
    function sessionWithProfile(): SessionState {
      const state = session();
      state.analysis.graph.nodes.push({
        id: PROFILE_NODE,
        kind: "pipeline_profile",
        label: profilePayload.id,
        attrs: {},
      });
      return state;
    }

    const askedFor = (calls: RecordedCall[]) =>
      calls.filter(isInspect).map((c) => new URLSearchParams(c.path.split("?")[1]).get("node_id"));

    it("the pane shows the profile the supernode stands for", async () => {
      const { calls } = inspectAnswers((call) =>
        call.path === inspectPath(session().session_id, { type: "node", nodeId: PROFILE_NODE })
          ? { status: 200, body: contract(profilePayload) }
          : { status: 404, body: { ok: false, reason: "node_not_found", message: "no such node" } },
      );
      renderPanel({ session: sessionWithProfile(), nodeId: SUPER_NODE });
      expect(await screen.findByTestId("entity-title")).toHaveTextContent(profilePayload.title);
      expect(screen.getByTestId("entity-panel")).toHaveAttribute("data-state", "ready");
      expect(screen.getByTestId("entity-kind")).toHaveTextContent("Pipeline profile");
      expect(screen.queryByTestId("entity-fallback")).toBeNull();
      expect(askedFor(calls)).toEqual([PROFILE_NODE]);
    });

    it("a supernode whose profile the topology graph does not hold asks for nothing", async () => {
      const { calls } = inspectAnswers({
        status: 404,
        body: { ok: false, reason: "node_not_found", message: "no such node" },
      });
      // The captured world has no pipeline profile.
      const { rerenderWith } = renderPanel({ nodeId: SUPER_NODE });
      await act(async () => {});
      expect(screen.getByTestId("entity-panel")).toHaveAttribute("data-state", "empty");
      expect(screen.queryByTestId("entity-fallback")).toBeNull();
      expect(screen.queryByTestId("entity-header")).toBeNull();
      expect(calls.filter(isInspect)).toEqual([]);

      // Two profile nodes that both answer to the id: not one node to show.
      const twice = sessionWithProfile();
      twice.analysis.graph.nodes.push({
        id: PROFILE_NODE,
        kind: "pipeline_profile",
        label: "a second one",
        attrs: {},
      });
      rerenderWith({ session: twice, nodeId: SUPER_NODE });
      await act(async () => {});
      expect(screen.getByTestId("entity-panel")).toHaveAttribute("data-state", "empty");
      expect(calls.filter(isInspect)).toEqual([]);
    });
  });

  it("fetches again when the revision changes and when the selection changes", async () => {
    const renamed = contract(productPayload);
    renamed.title = "Alpha Card";
    let answer: InspectPayload = contract(productPayload);
    const { calls } = inspectAnswers(() => ({ status: 200, body: answer }));
    const { rerenderWith } = renderPanel({ session: session(4) });
    expect(await screen.findByTestId("entity-title")).toHaveTextContent("Alpha Prepaid Card");
    expect(calls).toHaveLength(1);

    // A re-render with nothing new does not fetch.
    rerenderWith({ session: session(4) });
    expect(calls).toHaveLength(1);

    // A confirm, an undo or a redo moves the revision.
    answer = renamed;
    rerenderWith({ session: session(5) });
    await waitFor(() => expect(screen.getByTestId("entity-title")).toHaveTextContent("Alpha Card"));
    expect(calls).toHaveLength(2);
    expect(screen.getByTestId("entity-panel")).toHaveAttribute("data-revision", "5");

    answer = contract(popPayload);
    rerenderWith({ session: session(5), nodeId: "pop:pop_main" });
    await waitFor(() => expect(screen.getByTestId("entity-title")).toHaveTextContent("Main Pop Segment"));
    expect(calls).toHaveLength(3);
    expect(calls[2].path).toContain("node_id=pop%3Apop_main");
  });

  it("the edits of a form end when the confirmed revision arrives", async () => {
    const user = userEvent.setup();
    inspectAnswers({ status: 200, body: contract(productPayload) });
    const { rerenderWith } = renderPanel({ mode: "edit", session: session(1) });
    await screen.findByTestId("entity-header");
    const label = screen.getByTestId("entity-input-product_label");
    await user.type(label, " v2");
    // Switching to Inspect and back keeps what was typed.
    rerenderWith({ mode: "inspect", session: session(1) });
    expect(inputs()).toHaveLength(0);
    rerenderWith({ mode: "edit", session: session(1) });
    expect((screen.getByTestId("entity-input-product_label") as HTMLInputElement).value).toBe(
      "Alpha Prepaid Card v2",
    );
    rerenderWith({ mode: "edit", session: session(2) });
    await waitFor(() =>
      expect((screen.getByTestId("entity-input-product_label") as HTMLInputElement).value).toBe(
        "Alpha Prepaid Card",
      ),
    );
    expect(screen.getByTestId("entity-preview")).toBeDisabled();
  });

  it("ignores an answer that arrives after a newer selection", async () => {
    const pending: { path: string; resolve: (r: Response) => void }[] = [];
    globalThis.fetch = vi.fn(
      (input: RequestInfo | URL) =>
        new Promise<Response>((resolve) => pending.push({ path: String(input), resolve })),
    ) as typeof fetch;
    const { rerenderWith } = renderPanel();
    expect(screen.getByTestId("entity-loading")).toBeInTheDocument();
    // While the first answer is on its way the header already names the node.
    expect(screen.getByTestId("entity-title")).toHaveTextContent("Alpha Prepaid Card");
    expect(screen.queryByTestId("entity-section")).toBeNull();
    rerenderWith({ nodeId: "pop:pop_main" });
    expect(pending).toHaveLength(2);
    // The newer selection answers first, the older one late.
    await act(async () => {
      pending[1].resolve(respond(200, contract(popPayload)));
    });
    await waitFor(() => expect(screen.getByTestId("entity-title")).toHaveTextContent("Main Pop Segment"));
    await act(async () => {
      pending[0].resolve(respond(200, contract(productPayload)));
    });
    expect(screen.getByTestId("entity-title")).toHaveTextContent("Main Pop Segment");
    expect(screen.getByTestId("entity-kind")).toHaveTextContent("Pop");
    expect(screen.queryByTestId("entity-shape")).toHaveTextContent("Banked Pop");
  });

  it("asks for a selected edge by its ends and kind, and shows the link as a form", async () => {
    const user = userEvent.setup();
    const { calls } = inspectAnswers({ status: 200, body: contract(linkPayload) });
    const edge = {
      source: "pop:pop_main",
      target: PRODUCT_NODE,
      kind: "linked_to" as const,
      attrs: { known: true, onboarded_count: 0 },
    };
    const { onPreview } = renderPanel({ nodeId: null, mode: "edit", target: { kind: "edge", edge } });
    await screen.findByTestId("entity-header");
    expect(calls[0].path).toBe(
      `/session/${session().session_id}/inspect?edge_source=pop%3Apop_main&edge_target=product%3Avendor_alpha%2Fprod_prepaid_alpha&edge_kind=linked_to`,
    );
    expect(screen.getByTestId("entity-kind")).toHaveTextContent("Product link");
    await user.click(screen.getByTestId("entity-input-known"));
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenCalledWith([
      {
        op: "update_product_link",
        args: { pop_id: "pop_main", vendor_id: "vendor_alpha", product_id: "prod_prepaid_alpha", known: false },
      },
    ]);
  });

  it("an edge the service has no fields for falls back to the edge's own attributes", async () => {
    inspectAnswers({ status: 404, body: { ok: false, reason: "node_not_found", message: "no" } });
    renderPanel({
      nodeId: null,
      target: {
        kind: "edge",
        edge: { source: "vendor:vendor_alpha", target: PRODUCT_NODE, kind: "owns", attrs: { since: 1 } },
      },
    });
    await screen.findByTestId("entity-fallback");
    expect(fieldsByKey()).toEqual(["source", "target", "since"]);
    expect(within(fieldEl("target")).getByTestId("entity-field-value")).toHaveTextContent(PRODUCT_NODE);
  });
});

describe("reading the form", () => {
  const base: InspectField = {
    key: "k",
    label: "K",
    value: null,
    type: "string",
    options: null,
    path: "",
    edit: { op: "op", arg: "k", args: {} },
    help: null,
  };
  const f = (extra: Partial<InspectField>): InspectField => ({ ...base, ...extra });

  it("formats a value by its type", () => {
    expect(fieldText({ type: "money", value: { amount: 15000, currency: "USD" } })).toBe("15000 USD");
    expect(fieldText({ type: "money", value: 12.5 })).toBe("12.5");
    expect(fieldText({ type: "boolean", value: true })).toBe("yes");
    expect(fieldText({ type: "boolean", value: false })).toBe("no");
    expect(fieldText({ type: "enum", value: "dual_message" })).toBe("dual_message");
    expect(fieldText({ type: "list", value: ["a", "b"] })).toBe("a, b");
    expect(fieldText({ type: "list", value: [] })).toBe("none");
    expect(fieldText({ type: "object", value: { min: 0.1, max: 0.2 } })).toBe("min: 0.1 · max: 0.2");
    expect(fieldText({ type: "integer", value: 0 })).toBe("0");
    expect(fieldText({ type: "string", value: null })).toBe("—");
  });

  it("reads a draft as unchanged, changed or unreadable", () => {
    const text = f({ value: "a" });
    expect(readDraft(text, undefined)).toEqual({ state: "unchanged" });
    expect(readDraft(text, { text: "a", currency: "" })).toEqual({ state: "unchanged" });
    expect(readDraft(text, { text: " b ", currency: "" })).toEqual({ state: "changed", value: "b" });
    expect(readDraft(text, { text: "", currency: "" }).state).toBe("invalid");
    // An unauthored field left empty is not a change.
    expect(readDraft(f({ value: null }), { text: " ", currency: "" })).toEqual({ state: "unchanged" });

    const int = f({ type: "integer", value: 3 });
    expect(readDraft(int, { text: "4", currency: "" })).toEqual({ state: "changed", value: 4 });
    expect(readDraft(int, { text: "3.0", currency: "" })).toEqual({ state: "unchanged" });
    expect(readDraft(int, { text: "4.5", currency: "" })).toEqual({ state: "invalid", error: "Not a whole number." });

    const flag = f({ type: "boolean", value: null });
    expect(initialDraft(flag)).toEqual({ text: "false", currency: "" });
    expect(readDraft(flag, { text: "true", currency: "" })).toEqual({ state: "changed", value: true });

    // Money keeps the form it is typed in: a scalar without a currency.
    const money = f({ type: "money", value: { amount: 200, currency: "USD" } });
    expect(readDraft(money, { text: "200.00", currency: "USD" })).toEqual({ state: "unchanged" });
    expect(readDraft(money, { text: "250", currency: "USD" })).toEqual({
      state: "changed",
      value: { amount: 250, currency: "USD" },
    });
    expect(readDraft(money, { text: "250", currency: "" })).toEqual({ state: "changed", value: 250 });
    expect(readDraft(f({ type: "money", value: 30 }), { text: "35", currency: "" })).toEqual({
      state: "changed",
      value: 35,
    });
    expect(readDraft(f({ type: "money", value: null }), { text: "", currency: "USD" }).state).toBe("invalid");

    // Text that is no number is said, authored or not; so is a number in a
    // notation the box does not take.
    for (const typed of ["5e", "3-", "0,5", "0x10", "1e999", "--1"]) {
      for (const field of [f({ type: "number", value: null }), int, f({ type: "money", value: null }), money]) {
        expect(readDraft(field, { text: typed, currency: "" }), `${field.type} ${typed}`).toEqual({
          state: "invalid",
          error: "Not a number.",
        });
      }
    }
    expect(readDraft(f({ type: "number", value: null }), { text: " 5e-2 ", currency: "" })).toEqual({
      state: "changed",
      value: 0.05,
    });
    expect(readDraft(f({ type: "number", value: null }), { text: "-.5", currency: "" })).toEqual({
      state: "changed",
      value: -0.5,
    });

    // An authored value that is not among the options stays selectable.
    const ref = f({ type: "ref", value: "gone", options: ["a", "b"] });
    expect(initialDraft(ref)).toEqual({ text: "0", currency: "" });
    expect(readDraft(ref, { text: "2", currency: "" })).toEqual({ state: "changed", value: "b" });
    // An enum without options is a text field.
    expect(readDraft(f({ type: "enum", value: "x" }), { text: "y", currency: "" })).toEqual({
      state: "changed",
      value: "y",
    });
    // An open shape is the one raw input. The same JSON with its keys in
    // another order is not a change.
    const open = fieldContext(
      f({ type: "object", value: null, edit: { op: "update_fee", arg: "filter", args: {} } }),
      CATALOG,
    );
    const obj = f({ type: "object", value: { a: 1, b: 2 }, edit: { op: "update_fee", arg: "filter", args: {} } });
    expect(inputKind(obj, open)).toBe("json");
    expect(readDraft(obj, { text: '{"b": 2, "a": 1}', currency: "" }, open)).toEqual({ state: "unchanged" });
    expect(readDraft(obj, { text: '{"a": 2}', currency: "" }, open)).toEqual({ state: "changed", value: { a: 2 } });
    expect(readDraft(obj, { text: "{a: 2", currency: "" }, open).state).toBe("invalid");
    // An object the catalog publishes no shape for has no input: nothing typed, nothing read.
    expect(inputKind(obj, null)).toBe("form");
    expect(readDraft(obj, { text: '{"a": 2}', currency: "" }, null)).toEqual({ state: "unchanged" });
  });

  it("money is sent in a form the catalog takes: {amount} where the argument is the object alone", () => {
    const moneyField = (op: string, arg: string, value: unknown) => {
      const field = f({ key: arg, type: "money", value, edit: { op, arg, args: {} } });
      return { field, context: fieldContext(field, CATALOG) };
    };
    // The object alone, currency optional: an amount with no currency is {amount}.
    for (const op of ["set_fee_price", "set_demand_price"]) {
      const unset = moneyField(op, "count_cost", null);
      expect(unset.context?.schema.type).toBe("object");
      expect(readDraft(unset.field, { text: "0.05", currency: "" }, unset.context)).toEqual({
        state: "changed",
        value: { amount: 0.05 },
      });
      expect(readDraft(unset.field, { text: "0.05", currency: "EUR" }, unset.context)).toEqual({
        state: "changed",
        value: { amount: 0.05, currency: "EUR" },
      });
      // An authored price with its currency cleared is {amount} too.
      const priced = moneyField(op, "count_cost", { amount: 0.01, currency: "USD" });
      expect(readDraft(priced.field, { text: "0.01", currency: "" }, priced.context)).toEqual({
        state: "changed",
        value: { amount: 0.01 },
      });
      expect(readDraft(priced.field, { text: "0.010", currency: "USD" }, priced.context)).toEqual({
        state: "unchanged",
      });
    }
    // The object alone with its currency required: the pane asks for it.
    const fixed = moneyField("update_non_payment_step", "fixed_amount", null);
    expect(fixed.context?.schema.required).toContain("currency");
    expect(readDraft(fixed.field, { text: "5", currency: "" }, fixed.context)).toEqual({
      state: "invalid",
      error: "Give a currency.",
    });
    expect(readDraft(fixed.field, { text: "5", currency: "USD" }, fixed.context)).toEqual({
      state: "changed",
      value: { amount: 5, currency: "USD" },
    });
    // A number or a money object: the amount alone stays the number.
    for (const [op, arg] of [
      ["set_own_funds", "opening_amount"],
      ["update_non_payment_step", "overdue_amount"],
      ["update_product_link", "load_target_amount"],
    ]) {
      const either = moneyField(op, arg, null);
      expect(either.context?.schema["x-shape"], `${op}.${arg}`).toBe("money");
      expect(readDraft(either.field, { text: "35", currency: "" }, either.context)).toEqual({
        state: "changed",
        value: 35,
      });
    }
  });

  it("groups changed fields by operation and id arguments, whatever the key order", () => {
    const payload: InspectPayload = {
      node_id: "n",
      kind: "product",
      id: "p",
      title: "P",
      shape: null,
      sections: [
        {
          title: "A",
          fields: [
            f({ key: "x", value: 1, type: "integer", edit: { op: "update", arg: "x", args: { a: 1, b: 2 } } }),
            f({ key: "y", value: "old", edit: { op: "update", arg: "y", args: { b: 2, a: 1 } } }),
            f({ key: "z", value: "ro", edit: null }),
          ],
          rows: null,
        },
      ],
      actions: [],
      raw: {},
    };
    const reading = readForm(payload, {
      "s0:f:0:x": { text: "2", currency: "" },
      "s0:f:1:y": { text: "new", currency: "" },
      "s0:f:2:z": { text: "ignored", currency: "" },
    });
    expect(reading.changed).toBe(2);
    expect(reading.invalid).toBe(0);
    expect(reading.operations).toEqual([{ op: "update", args: { a: 1, b: 2, x: 2, y: "new" } }]);
  });

  it("builds the inspect path for a node and for an edge", () => {
    expect(inspectPath("s 1", { type: "node", nodeId: "product:vendor_a/prod b" })).toBe(
      "/session/s%201/inspect?node_id=product%3Avendor_a%2Fprod%20b",
    );
    expect(inspectPath("s", { type: "edge", source: "pop:p", target: "product:v/x", kind: "spends_at" })).toBe(
      "/session/s/inspect?edge_source=pop%3Ap&edge_target=product%3Av%2Fx&edge_kind=spends_at",
    );
  });
});

describe("EntityPanel on the answers of the service", () => {
  const SELECTIONS: [string, string, string][] = [
    ["product_issuer", "product", "Product"],
    ["product_channel", "product", "Product"],
    ["pop", "pop", "Pop"],
    ["fee", "pv_fee", "Fee"],
    ["profile", "pipeline_profile", "Pipeline profile"],
  ];

  it.each(SELECTIONS)(
    "Inspect shows every field of the captured %s labeled and read-only (criterion 17)",
    async (name, kind, kindText) => {
      const answer = service(name);
      const payload = answer.body;
      expect(payload.kind).toBe(kind);
      inspectAnswers(answer);
      renderPanel({ nodeId: payload.node_id });
      await screen.findByTestId("entity-header");
      expect(screen.getByTestId("entity-kind")).toHaveTextContent(kindText);
      expect(screen.getByTestId("entity-title")).toHaveTextContent(payload.title);
      expect(screen.getByTestId("entity-id")).toHaveTextContent(payload.id);
      // One labeled value per field of the answer, in its order.
      const fields = allFields(payload);
      expect(fields.length).toBeGreaterThan(3);
      const shown = screen.getAllByTestId("entity-field");
      expect(shown.map((el) => el.getAttribute("data-key"))).toEqual(fields.map((f) => f.key));
      shown.forEach((el, idx) => {
        expect(within(el).getByTestId("entity-field-label")).toHaveTextContent(fields[idx].label);
        expect(within(el).getByTestId("entity-field-value").textContent).not.toBe("");
        expect(el).toBeVisible();
      });
      expect(screen.getAllByTestId("entity-section").map((el) => el.getAttribute("data-title"))).toEqual(
        payload.sections.map((section) => section.title),
      );
      // Read-only, and the raw payload is a collapsed secondary view.
      expect(inputs()).toHaveLength(0);
      expect(screen.queryByTestId("entity-action")).toBeNull();
      expect(screen.getByTestId("entity-raw")).not.toHaveAttribute("open");
      expect(screen.getByTestId("entity-raw-json")).not.toBeVisible();
      expect(JSON.parse(screen.getByTestId("entity-raw-json").textContent ?? "")).toEqual(payload.raw);
      if (payload.shape) {
        expect(screen.getByTestId("entity-shape")).toHaveTextContent(
          `${payload.shape.label} · ${payload.shape.kit}`,
        );
        expect(screen.getByTestId("entity-shape")).toHaveAttribute("title", payload.shape.why);
      } else {
        expect(screen.queryByTestId("entity-shape")).toBeNull();
      }
    },
  );

  it.each(SELECTIONS)(
    "Edit turns exactly the fields of the captured %s that carry an edit hint into inputs",
    async (name) => {
      const answer = service(name);
      const payload = answer.body;
      inspectAnswers(answer);
      renderPanel({ nodeId: payload.node_id, mode: "edit" });
      await screen.findByTestId("entity-header");
      const fields = allFields(payload);
      const shown = screen.getAllByTestId("entity-field");
      expect(shown).toHaveLength(fields.length);
      shown.forEach((el, idx) => {
        const editable = fields[idx].edit !== null;
        expect(el.getAttribute("data-editable")).toBe(editable ? "true" : "false");
        // A control: an input, or the Add button of a group that is not authored.
        expect(el.querySelector("input, select, textarea, button") !== null).toBe(editable);
        expect(el).toHaveAttribute("data-changed", "false");
        // No field falls back to "open the form": the catalog has its shape.
        expect(el.getAttribute("data-input")).not.toBe("form");
      });
      // A raw JSON input only where the catalog marks the shape open.
      for (const box of document.querySelectorAll<HTMLElement>("[data-testid='entity-panel'] textarea")) {
        const holder = box.closest<HTMLElement>("[data-testid='entity-field']")!;
        const field = fields[shown.indexOf(holder)];
        const jsonBox = box.getAttribute("data-open-shape") === "true";
        if (jsonBox) {
          const entry = [...CATALOG.operations, ...CATALOG.kits].find((e) => e.name === field.edit?.op);
          expect(entry?.arguments.properties[field.edit!.arg]["x-open-shape"]).toBe(true);
        } else {
          // The multi-line box of a long text.
          expect(field.type).toBe("string");
        }
      }
      expect(fields.some((f) => f.edit !== null)).toBe(true);
      expect(fields.some((f) => f.edit === null)).toBe(true);
      // Nothing is a change until the author types.
      expect(screen.getByTestId("entity-preview")).toBeDisabled();
      expect(screen.getByTestId("entity-batch-summary")).toHaveTextContent("No changes");
      // Every action of the entity and of its rows is a button.
      const actions = [
        ...payload.sections.flatMap((s) => (s.rows ?? []).flatMap((r) => r.actions)),
        ...payload.actions,
      ];
      expect(screen.getAllByTestId("entity-action")).toHaveLength(actions.length);
    },
  );

  it("the shape of an issuer, a channel, a banked Pop and a path profile is named", () => {
    expect(service("product_issuer").body.shape?.kit).toBe("kit_prepaid_issuer");
    expect(service("product_channel").body.shape?.kit).toBe("kit_channel");
    expect(service("pop").body.shape?.kit).toBe("kit_bank_pop");
    expect(service("profile").body.shape?.kit).toBe("kit_path_sink");
  });

  it("a pair of fields that are each other's companion previews as one operation with both new values", async () => {
    const user = userEvent.setup();
    const answer = service("product_issuer");
    const fields = allFields(answer.body);
    const role = fields.find((f) => f.key === "settlement_claim_ref.custodian_role")!;
    const ref = fields.find((f) => f.key === "settlement_claim_ref.claim_ref")!;
    // The service hands each half the current value of the other.
    expect(role.edit).toMatchObject({ op: "set_settlement_claim_ref", arg: "custodian_role" });
    expect(role.edit!.args.claim_ref).toBe(ref.value);
    expect(ref.edit!.args.custodian_role).toBe(role.value);
    inspectAnswers(answer);
    const { onPreview } = renderPanel({ mode: "edit" });
    await screen.findByTestId("entity-header");

    // One half changed: the other goes with it at its current value.
    const ids = idArgs(role, "claim_ref");
    expect(ids).toEqual(idArgs(ref, "custodian_role"));
    const refInput = screen.getByTestId("entity-input-settlement_claim_ref.claim_ref");
    await user.clear(refInput);
    await user.type(refInput, "another_claim");
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenLastCalledWith([
      {
        op: "set_settlement_claim_ref",
        args: { ...ids, custodian_role: role.value, claim_ref: "another_claim" },
      },
    ]);

    // Both halves changed: one operation, and neither new value is lost to
    // the old one the other half carries.
    const roleInput = screen.getByTestId("entity-input-settlement_claim_ref.custodian_role");
    await user.clear(roleInput);
    await user.type(roleInput, "another_role");
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenLastCalledWith([
      {
        op: "set_settlement_claim_ref",
        args: { ...ids, custodian_role: "another_role", claim_ref: "another_claim" },
      },
    ]);
    // The fee claim, the same pair under another operation, is not touched.
    expect(fieldEl("fee_claim_ref.claim_ref")).toHaveAttribute("data-changed", "false");
  });

  it("a renamed key keeps the arguments that address the row (a spending need)", async () => {
    const user = userEvent.setup();
    const answer = service("pop");
    inspectAnswers(answer);
    const { onPreview } = renderPanel({ mode: "edit", nodeId: answer.body.node_id });
    await screen.findByTestId("entity-header");
    // The needs: the rows that carry a share and a category.
    const { rows, shown: needs } = rowsWithField(answer.body, "share");
    const first = rows[0];
    const share = first.fields.find((f) => f.key === "share")!;
    const category = first.fields.find((f) => f.key === "category")!;
    expect(share.edit!.op).toBe(category.edit!.op);
    const categoryInput = within(needs[0]).getByTestId("entity-input-category");
    await user.clear(categoryInput);
    await user.type(categoryInput, "another_category");
    const shareInput = within(needs[0]).getByTestId("entity-input-share");
    await user.clear(shareInput);
    await user.type(shareInput, "0.35");
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenCalledWith([
      {
        op: share.edit!.op,
        args: { ...share.edit!.args, [category.edit!.arg]: "another_category", share: 0.35 },
      },
    ]);
    // The address of the need is still in the batch, beside its new name.
    const sent = onPreview.mock.calls[0][0][0].args;
    expect(category.edit!.arg).not.toBe("category");
    expect(sent.category).toBe(category.value);
    expect(sent.pop_id).toBe(answer.body.id);
  });

  it("a list of declared values is a set of checkboxes (the classes a channel accepts)", async () => {
    const user = userEvent.setup();
    const answer = service("product_channel");
    const accepted = allFields(answer.body).find((f) => f.key === "accepted_instrument_classes")!;
    expect(accepted.type).toBe("list");
    expect(Array.isArray(accepted.options)).toBe(true);
    inspectAnswers(answer);
    const { onPreview } = renderPanel({ mode: "edit", nodeId: answer.body.node_id });
    await screen.findByTestId("entity-header");
    const group = screen.getByTestId("entity-input-accepted_instrument_classes");
    const boxes = within(group).getAllByTestId("entity-input-accepted_instrument_classes-option") as HTMLInputElement[];
    expect(boxes.map((b) => b.getAttribute("data-value"))).toEqual(accepted.options);
    expect(boxes.filter((b) => b.checked).map((b) => b.getAttribute("data-value"))).toEqual(accepted.value);
    const other = boxes.find((b) => !b.checked)!;
    await user.click(other);
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenCalledWith([
      {
        op: accepted.edit!.op,
        args: {
          ...accepted.edit!.args,
          accepted_instrument_classes: [...(accepted.value as string[]), other.getAttribute("data-value")],
        },
      },
    ]);
    // Unticking it again is no change.
    await user.click(other);
    expect(screen.getByTestId("entity-preview")).toBeDisabled();
  });

  it("a composite reference reads as its ids, in Inspect and as an option", async () => {
    const answer = service("pop");
    const custodian = allFields(answer.body).find((f) => f.key === "custodian_product")!;
    // The custodian of a banked Pop is addressed by two ids.
    const parts = Object.values(custodian.value as Record<string, unknown>);
    expect(parts.length).toBeGreaterThan(1);
    expect(parts.every((part) => typeof part === "string")).toBe(true);
    const text = parts.join(" / ");
    expect(refText(custodian.value)).toBe(text);
    inspectAnswers(answer);
    const { rerenderWith } = renderPanel({ nodeId: answer.body.node_id });
    await screen.findByTestId("entity-header");
    expect(within(fieldEl("custodian_product")).getByTestId("entity-field-value")).toHaveTextContent(text);
    expect(within(fieldEl("custodian_product")).getByTestId("entity-field-value").textContent).not.toContain("{");
    rerenderWith({ nodeId: answer.body.node_id, mode: "edit" });
    const select = screen.getByTestId("entity-input-custodian_product") as HTMLSelectElement;
    expect(select.selectedOptions[0].textContent).toBe(text);
  });

  it("the captured link of a Pop to an instrument is a form of its own (a selected edge)", async () => {
    const user = userEvent.setup();
    const answer = service("product_link_edge");
    const edge = answer.body.edge!;
    const { calls } = inspectAnswers(answer);
    const { onPreview, onOpenOperation } = renderPanel({
      nodeId: null,
      mode: "edit",
      target: { kind: "edge", edge: { ...edge, kind: "linked_to", attrs: {} } },
    });
    await screen.findByTestId("entity-header");
    expect(calls[0].path).toContain(`edge_kind=${edge.kind}`);
    expect(screen.getByTestId("entity-kind")).toHaveTextContent("Product link");
    const fields = allFields(answer.body);
    const count = fields.find((f) => f.key === "onboarded_count")!;
    const amount = fields.find((f) => f.key === "load_target_amount")!;
    expect(amount.type).toBe("money");
    const onboarded = screen.getByTestId("entity-input-onboarded_count");
    await user.clear(onboarded);
    await user.type(onboarded, "120");
    const target = screen.getByTestId("entity-input-load_target_amount");
    await user.clear(target);
    await user.type(target, "150");
    await user.click(screen.getByTestId("entity-preview"));
    // One operation on the link, addressed by the ids the service gave; the
    // amount keeps the form it is authored in.
    expect(onPreview).toHaveBeenCalledWith([
      {
        op: count.edit!.op,
        args: {
          ...count.edit!.args,
          onboarded_count: 120,
          load_target_amount: isMoneyObject(amount.value)
            ? { amount: 150, currency: amount.value.currency }
            : 150,
        },
      },
    ]);
    expect(amount.edit!.op).toBe(count.edit!.op);
    expect(amount.edit!.args).toEqual(count.edit!.args);
    const captured = answer.body.actions.find((a) => a.kind === "delete")!;
    const del = screen.getAllByTestId("entity-action").find((b) => b.getAttribute("data-kind") === "delete")!;
    expect(del).toHaveClass("wb-btn-danger");
    await user.click(del);
    expect(onOpenOperation).toHaveBeenLastCalledWith(captured.op, captured.args);
  });

  it("a long text is a multi-line box, and a small object is one line of JSON", async () => {
    const answer = service("fee");
    const fields = allFields(answer.body);
    const editableStrings = fields.filter(
      (f) => f.edit !== null && f.type === "string" && typeof f.value === "string" && f.value !== "",
    );
    // The n-th input of a key is the n-th editable field of that key.
    const inputOf = (field: InspectField) =>
      screen.getAllByTestId(`entity-input-${field.key}`)[
        fields.filter((f) => f.key === field.key && f.edit !== null).indexOf(field)
      ];
    // The text of a non-payment step is long; an id or a role is short.
    const long = editableStrings.find((f) => (f.value as string).length > 44)!;
    const short = editableStrings.find((f) => (f.value as string).length <= 44)!;
    expect(long).toBeDefined();
    expect(short).toBeDefined();
    inspectAnswers(answer);
    renderPanel({ mode: "edit", nodeId: answer.body.node_id });
    await screen.findByTestId("entity-header");
    const box = inputOf(long) as HTMLTextAreaElement;
    expect(box.tagName).toBe("TEXTAREA");
    expect(box.value).toBe(long.value);
    // A short string stays a one-line input.
    expect(inputOf(short).tagName).toBe("INPUT");
    expect((inputOf(short) as HTMLInputElement).value).toBe(short.value);
    expect(jsonText({ product_id: "prod_scheme_access" })).toBe('{"product_id":"prod_scheme_access"}');
    expect(jsonText([{ geography: "domestic", category: "grocery", presence: "in_person" }])).toContain("\n");
  });

  it("a section can be folded, and a diagnostic that names a field of the entity unfolds it", async () => {
    const answer = service("product_issuer");
    inspectAnswers(answer);
    const props = {
      session: session(),
      mode: "edit" as const,
      nodeId: PRODUCT_NODE,
      onPreview: vi.fn(),
      onOpenOperation: vi.fn(),
    };
    const page = (focus: FieldFocus | null) => (
      <FieldFocusProvider value={focus}>
        <EntityPanel {...props} />
      </FieldFocusProvider>
    );
    const { rerender } = render(page(null));
    await screen.findByTestId("entity-header");
    const folds = () => [...document.querySelectorAll<HTMLDetailsElement>("details.wb-entity-fold")];
    // Every section is open until the author folds it.
    expect(folds().length).toBe(answer.body.sections.length);
    expect(folds().every((fold) => fold.open)).toBe(true);
    // The section that holds the onboarding friction, whatever its title.
    const frictions = fieldEl("onboarding_friction").closest<HTMLDetailsElement>("details.wb-entity-fold")!;
    frictions.open = false;
    expect(screen.getByTestId("entity-input-onboarding_friction")).not.toBeVisible();
    // The field keeps its document path, which is how a diagnostic finds it.
    const friction = allFields(answer.body).find((f) => f.key === "onboarding_friction")!;
    expect(fieldEl("onboarding_friction")).toHaveAttribute("data-path", friction.path);
    // A diagnostic of another node changes nothing here.
    rerender(page({ nodeId: "pop:pop_main", path: friction.path, code: "E_FRICTION_RANGE_INVALID", nonce: 1 }));
    expect(frictions.open).toBe(false);
    rerender(page({ nodeId: PRODUCT_NODE, path: friction.path, code: "E_FRICTION_RANGE_INVALID", nonce: 2 }));
    expect(frictions.open).toBe(true);
    expect(screen.getByTestId("entity-input-onboarding_friction")).toBeVisible();
  });

  // Finding frontend-fixtures-stale: the captured answers were older than the
  // service (no kit action anywhere; kit entries of an earlier catalogue).
  // These checks are on the structure of the two captures, never on wording.
  describe("frontend-fixtures-stale: the captures are of one service and one template", () => {
    const kits = (kitCatalog as unknown as { kits: CatalogEntry[] }).kits;
    const meta = (fixture: unknown) => fixture as { _template?: unknown; _captured_at?: unknown };

    it("both fixtures record the template and the time of their capture, and they are the same capture", () => {
      expect(typeof meta(inspectCaptured)._template).toBe("string");
      expect(meta(kitCatalog)._template).toBe(meta(inspectCaptured)._template);
      expect(Number.isNaN(Date.parse(String(meta(inspectCaptured)._captured_at)))).toBe(false);
      expect(meta(kitCatalog)._captured_at).toBe(meta(inspectCaptured)._captured_at);
    });

    it("an entity offers the kits that apply to it, and each is a kit of the captured catalogue", async () => {
      const kitNames = new Set(kits.map((kit) => kit.name));
      const offered = CAPTURED_PAYLOADS.flatMap((name) => {
        const payload = service(name).body;
        return [...payload.actions, ...payload.sections.flatMap((s) => (s.rows ?? []).flatMap((r) => r.actions))]
          .filter((action) => action.kind === "kit")
          .map((action) => ({ name, op: action.op }));
      });
      // A capture from before the kits were registered has none.
      expect(offered.length).toBeGreaterThan(0);
      for (const action of offered) expect(kitNames.has(action.op), `${action.name}: ${action.op}`).toBe(true);
      // The shape the service names on an entity is a kit of the catalogue too.
      for (const name of CAPTURED_PAYLOADS) {
        const shape = service(name).body.shape;
        if (shape) expect(kitNames.has(shape.kit), `${name}: ${shape.kit}`).toBe(true);
      }

      // In Edit the pane shows them as actions that open the kit's form.
      const user = userEvent.setup();
      const withKit = service(offered[0].name);
      inspectAnswers(withKit);
      const { onOpenOperation } = renderPanel({ mode: "edit", nodeId: withKit.body.node_id });
      await screen.findByTestId("entity-header");
      const buttons = screen.getAllByTestId("entity-action").filter((b) => b.getAttribute("data-kind") === "kit");
      const captured = withKit.body.actions.filter((action) => action.kind === "kit");
      expect(buttons.map((b) => b.getAttribute("data-op"))).toEqual(captured.map((action) => action.op));
      await user.click(buttons[0]);
      expect(onOpenOperation).toHaveBeenLastCalledWith(captured[0].op, captured[0].args);
    });

    it("every captured answer has the fields of the contract the pane reads", () => {
      expect(CAPTURED_PAYLOADS.length).toBeGreaterThan(4);
      for (const name of CAPTURED_PAYLOADS) {
        const payload = service(name).body;
        expect(typeof payload.node_id, name).toBe("string");
        expect(typeof payload.kind, name).toBe("string");
        expect(typeof payload.title, name).toBe("string");
        expect(Array.isArray(payload.actions), name).toBe(true);
        for (const action of payload.actions) {
          expect(typeof action.op, name).toBe("string");
          expect(typeof action.kind, name).toBe("string");
          expect(typeof action.label, name).toBe("string");
        }
        for (const field of allFields(payload)) {
          expect(typeof field.key, name).toBe("string");
          expect(typeof field.label, name).toBe("string");
          expect(typeof field.type, name).toBe("string");
          if (field.edit) {
            expect(typeof field.edit.op, `${name}.${field.key}`).toBe("string");
            expect(typeof field.edit.arg, `${name}.${field.key}`).toBe("string");
          }
        }
      }
    });
  });
});

// ADR-0012 decision 26: "Forms are structured at every depth... A raw JSON
// input remains only for a value whose shape chapter 40 leaves open." Spec 97
// §Editor UI: "In Edit, the same pane is a form."
describe("EntityPanel in Edit: objects and lists are structured controls", () => {
  const inputs = (key: string) => screen.getAllByTestId(`entity-input-${key}`);

  it("every object or list field of the captured answers has the catalog's shape, and only an open shape is JSON", () => {
    const seen: Record<string, number> = {};
    let readBack = 0;
    for (const name of CAPTURED_PAYLOADS) {
      for (const field of allFields(service(name).body)) {
        if (!field.edit) continue;
        const context = fieldContext(field, CATALOG);
        const kind = inputKind(field, context);
        if (field.type !== "object" && field.type !== "list") continue;
        seen[kind] = (seen[kind] ?? 0) + 1;
        if (kind === "json") expect(context?.schema["x-open-shape"], `${name}.${field.key}`).toBe(true);
        else expect(["structured", "multi"], `${name}.${field.key}`).toContain(kind);
        // Untouched, it is no change.
        expect(readDraft(field, initialDraft(field, context), context)).toEqual({ state: "unchanged" });
        // And what its controls read back for the authored value is the
        // authored value: every control is read, none is dropped.
        if (kind !== "structured" || field.value === null || field.value === undefined) continue;
        const report: FormReport = { errors: {}, warnings: [] };
        const back = readField(
          context!.schema,
          structuredInitial(field, context!),
          context!.frames,
          field.edit.arg,
          report,
        );
        expect(report.errors, `${name}.${field.key}`).toEqual({});
        expect(back, `${name}.${field.key}`).toEqual({ given: true, value: field.value });
        readBack += 1;
      }
    }
    expect(readBack).toBeGreaterThan(15);
    expect(seen.structured).toBeGreaterThan(15);
    expect(seen.json).toBeGreaterThan(0);
    expect(seen.form).toBeUndefined();
  });

  // Shapes the captured answers do not hold in a structured field: a flag
  // of a selector, the claim of a claim end, the presence of a served need.
  it.each<{ op: string; arg: string; value: unknown }>([
    { op: "set_role_binding", arg: "selector", value: { local: true } },
    { op: "set_role_binding", arg: "selector", value: { product_id: "prod_x", agent_id: "vendor_x" } },
    { op: "update_asset_transfer", arg: "source_claim", value: { custodian_role: "bank_role", claim_ref: "settlement" } },
    { op: "update_asset_transfer", arg: "destination_claim", value: { custodian_role: "bank_role", claim_ref: "fees" } },
    { op: "update_payment_policy", arg: "source_claim", value: { custodian_role: "bank_role", claim_ref: "fees" } },
    {
      op: "update_product",
      arg: "served_needs",
      value: [
        { geography: "domestic", category: "grocery", presence: "in_person" },
        { geography: "overseas", category: "travel", presence: "e_com" },
      ],
    },
  ])("$op, argument $arg: the controls read the authored value back whole ($value)", ({ op, arg, value }) => {
    const field: InspectField = {
      key: arg,
      label: arg,
      value,
      type: Array.isArray(value) ? "list" : "object",
      options: null,
      path: "",
      edit: { op, arg, args: {} },
      help: null,
    };
    const context = fieldContext(field, CATALOG);
    expect(inputKind(field, context)).toBe("structured");
    const report: FormReport = { errors: {}, warnings: [] };
    const back = readField(context!.schema, structuredInitial(field, context!), context!.frames, arg, report);
    expect(report.errors).toEqual({});
    expect(back).toEqual({ given: true, value });
    // And the pane reads the untouched field as unchanged.
    expect(readDraft(field, initialDraft(field, context), context)).toEqual({ state: "unchanged" });
  });

  it("a table whose codes the document holds as numbers is unchanged when a control is touched and restored", async () => {
    // The controls read a code back as text (`5411` -> "5411"). That is the
    // authored value read back, not a change of it.
    const user = userEvent.setup();
    const answer = service("product_channel");
    const table = allFields(answer.body).find((f) => f.key === "coding_table")!;
    const authored = table.value as Record<string, { mcc: unknown; threeds_rate: number }>;
    const category = Object.keys(authored).find((key) => key !== "default")!;
    for (const coding of Object.values(authored)) coding.mcc = Number(coding.mcc);
    expect(typeof authored[category].mcc).toBe("number");
    inspectAnswers(answer);
    const { onPreview } = renderPanel({ mode: "edit", nodeId: answer.body.node_id });
    await screen.findByTestId("entity-header");
    const block = inputs("coding_table")[0];
    const holder = block.closest<HTMLElement>("[data-testid='entity-field']")!;
    const rate = within(block).getByLabelText(`coding_table.${category}.threeds_rate`);
    await user.clear(rate);
    await user.type(rate, "0.9");
    expect(holder).toHaveAttribute("data-changed", "true");
    await user.clear(rate);
    await user.type(rate, String(authored[category].threeds_rate));
    expect(holder).toHaveAttribute("data-changed", "false");
    expect(within(holder).queryByTestId("entity-field-error")).toBeNull();
    expect(screen.getByTestId("entity-batch-summary")).toHaveTextContent("No changes");
    expect(screen.getByTestId("entity-preview")).toBeDisabled();
    expect(onPreview).not.toHaveBeenCalled();
  });

  it("the destinations of an intent are rows with a role picker; one changed part sends the whole list", async () => {
    const user = userEvent.setup();
    const answer = service("profile");
    const fields = allFields(answer.body).filter((f) => f.key === "destinations");
    const field = fields[0];
    const authored = field.value as Record<string, unknown>[];
    inspectAnswers(answer);
    const { onPreview } = renderPanel({ mode: "edit", nodeId: answer.body.node_id });
    await screen.findByTestId("entity-header");
    const block = inputs("destinations")[0];
    expect(block).toHaveAttribute("data-control", "structured");
    expect(block.querySelector("textarea")).toBeNull();
    expect(within(block).getByRole("group", { name: "destinations" })).toHaveAttribute(
      "data-count",
      String(authored.length),
    );
    // The role is a picker of the draft's entries; the policy a choice.
    const role = within(block).getByLabelText("destinations.0.destination_role") as HTMLInputElement;
    expect(role).toHaveAttribute("role", "combobox");
    expect(role.value).toBe(authored[0].destination_role);
    expect(within(block).getByLabelText("destinations.0.value_date_policy").tagName).toBe("SELECT");
    const outgoing = within(block).getByLabelText("destinations.0.outgoing_intent_id");
    await user.clear(outgoing);
    await user.type(outgoing, "Other-Id");
    const holder = block.closest<HTMLElement>("[data-testid='entity-field']")!;
    expect(holder).toHaveAttribute("data-changed", "true");
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenCalledWith([
      {
        op: field.edit!.op,
        args: { ...field.edit!.args, destinations: [{ ...authored[0], outgoing_intent_id: "Other-Id" }] },
      },
    ]);
    // Typed back, it is no change again.
    await user.clear(outgoing);
    await user.type(outgoing, authored[0].outgoing_intent_id as string);
    expect(holder).toHaveAttribute("data-changed", "false");
    expect(screen.getByTestId("entity-preview")).toBeDisabled();
  });

  it("a list can get a row, lose a row, and be sent empty on purpose", async () => {
    const user = userEvent.setup();
    const answer = service("fee");
    const field = allFields(answer.body).find((f) => f.key === "trigger_ids")!;
    const authored = field.value as string[];
    inspectAnswers(answer);
    const { onPreview } = renderPanel({ mode: "edit", nodeId: answer.body.node_id });
    await screen.findByTestId("entity-header");
    const block = inputs("trigger_ids")[0];
    const holder = block.closest<HTMLElement>("[data-testid='entity-field']")!;
    expect(within(block).getByLabelText("trigger_ids.0")).toHaveValue(authored[0]);
    await user.click(within(block).getByRole("button", { name: "Add a row to trigger_ids" }));
    await user.type(within(block).getByLabelText(`trigger_ids.${authored.length}`), "Another-Intent");
    await user.keyboard("{Escape}");
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenLastCalledWith([
      { op: "update_fee", args: { ...field.edit!.args, trigger_ids: [...authored, "Another-Intent"] } },
    ]);
    // Every row removed: not a value. An empty list is said on purpose.
    await user.click(screen.getByTestId("entity-reset"));
    for (let i = authored.length - 1; i >= 0; i -= 1) {
      await user.click(within(block).getByRole("button", { name: `Remove trigger_ids.${i}` }));
    }
    expect(within(holder).getByTestId("entity-field-error")).toHaveTextContent("An empty field is not sent");
    expect(screen.getByTestId("entity-preview")).toBeDisabled();
    await user.click(within(block).getByLabelText("Send trigger_ids as an empty list"));
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenLastCalledWith([
      { op: "update_fee", args: { ...field.edit!.args, trigger_ids: [] } },
    ]);
  });

  it("a coding table is key and value rows; a role selector is a choice of selector kind with its picker", async () => {
    const user = userEvent.setup();
    const answer = service("product_channel");
    const all = allFields(answer.body);
    const table = all.find((f) => f.key === "coding_table")!;
    const authored = table.value as Record<string, { mcc: unknown; threeds_rate: number }>;
    const category = Object.keys(authored).find((key) => key !== "default")!;
    inspectAnswers(answer);
    const { onPreview } = renderPanel({ mode: "edit", nodeId: answer.body.node_id });
    await screen.findByTestId("entity-header");
    const block = inputs("coding_table")[0];
    expect(block.querySelector("textarea")).toBeNull();
    expect(within(block).getByLabelText("coding_table.default.mcc")).toHaveValue(String(authored.default.mcc));
    const rate = within(block).getByLabelText(`coding_table.${category}.threeds_rate`);
    await user.clear(rate);
    await user.type(rate, "0.9");
    await user.click(screen.getByTestId("entity-preview"));
    const sent = onPreview.mock.calls[0][0][0] as { op: string; args: Record<string, unknown> };
    expect(sent.op).toBe("update_product");
    const expected: Record<string, unknown> = {};
    for (const [key, coding] of Object.entries(authored)) {
      expected[key] = { mcc: String(coding.mcc), threeds_rate: key === category ? 0.9 : coding.threeds_rate };
    }
    expect(sent.args).toEqual({ ...table.edit!.args, coding_table: expected });

    // A role binding: the kind of selector, then the product from the draft.
    const selector = all.find((f) => f.key === "selector")!;
    const kindOf = within(inputs("selector")[0]).getByLabelText("selector selector kind") as HTMLSelectElement;
    expect(kindOf.tagName).toBe("SELECT");
    const value = selector.value as Record<string, unknown>;
    expect(kindOf.value).toBe(value.local === true ? "local sink" : "product_id" in value ? "product" : "vendor");
  });

  it("an object that is not authored is added as a whole, and taken away again", async () => {
    const user = userEvent.setup();
    const payload = contract(productPayload);
    const friction = allFields(payload).find((f) => f.key === "onboarding_friction")!;
    // The same product with no friction authored.
    friction.value = null;
    inspectAnswers({ status: 200, body: payload });
    const { onPreview } = renderPanel({ mode: "edit" });
    await screen.findByTestId("entity-header");
    const block = inputs("onboarding_friction")[0];
    expect(within(block).queryByLabelText("onboarding_friction.min")).toBeNull();
    await user.click(within(block).getByRole("button", { name: "Add onboarding_friction" }));
    // Added and still empty: its required parts are named, nothing is sent.
    expect(screen.getByTestId("entity-preview")).toBeDisabled();
    await user.type(within(block).getByLabelText("onboarding_friction.min"), "0");
    await user.type(within(block).getByLabelText("onboarding_friction.max"), "0.5");
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenCalledWith([
      { op: "update_product", args: { ...friction.edit!.args, onboarding_friction: { min: 0, max: 0.5 } } },
    ]);
    // Removed again: as it was, no change.
    await user.click(within(block).getByRole("button", { name: "Remove onboarding_friction" }));
    expect(screen.getByTestId("entity-preview")).toBeDisabled();
    expect(screen.getByTestId("entity-batch-summary")).toHaveTextContent("No changes");
  });

  it("the open shape of a fee's filter is the one raw JSON input", async () => {
    const user = userEvent.setup();
    const answer = service("fee");
    const field = allFields(answer.body).find((f) => f.key === "filter")!;
    inspectAnswers(answer);
    const { onPreview } = renderPanel({ mode: "edit", nodeId: answer.body.node_id });
    await screen.findByTestId("entity-header");
    const box = screen.getByTestId("entity-input-filter") as HTMLTextAreaElement;
    expect(box.tagName).toBe("TEXTAREA");
    expect(box).toHaveAttribute("data-open-shape", "true");
    // It is the only JSON box of the pane.
    const boxes = [...document.querySelectorAll("[data-testid='entity-panel'] textarea")];
    expect(boxes.filter((el) => el.getAttribute("data-open-shape") === "true")).toEqual([box]);
    await user.click(box);
    await user.paste("{mcc: ");
    expect(within(fieldEl("filter")).getByTestId("entity-field-error")).toHaveTextContent("Not valid JSON");
    await user.clear(box);
    await user.click(box);
    await user.paste('{"mcc": ["5411"]}');
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenCalledWith([
      { op: "update_fee", args: { ...field.edit!.args, filter: { mcc: ["5411"] } } },
    ]);
  });

  it("without a shape from the catalog there is no input: the value, and a button that opens the operation's form", async () => {
    const user = userEvent.setup();
    const payload = contract(productPayload);
    const friction = allFields(payload).find((f) => f.key === "onboarding_friction")!;
    inspectAnswers({ status: 200, body: payload });
    const { onOpenOperation } = renderPanel({ mode: "edit", catalog: null });
    await screen.findByTestId("entity-header");
    const el = fieldEl("onboarding_friction");
    expect(el).toHaveAttribute("data-input", "form");
    expect(el.querySelector("input, select, textarea")).toBeNull();
    expect(el).toHaveTextContent("min");
    await user.click(within(el).getByRole("button", { name: "Edit in the operation form" }));
    expect(onOpenOperation).toHaveBeenCalledWith("update_product", {
      ...friction.edit!.args,
      onboarding_friction: friction.value,
    });
    expect(screen.getByTestId("entity-preview")).toBeDisabled();
  });
});
