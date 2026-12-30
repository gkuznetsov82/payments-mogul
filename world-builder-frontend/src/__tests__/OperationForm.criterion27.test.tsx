/* Spec 97 criterion 27: `create_vendor`, `create_pop`, `kit_prepaid_issuer`,
 * `kit_channel` and `kit_four_party_card_path` can each be filled in and
 * previewed with no JSON typed. Existing parties are chosen from pickers.
 * Required money facts are marked before submit.
 *
 * Each form is the service's own entry (fixtures/kitCatalog.json) and is
 * filled through its labeled controls and its pickers only. The arguments
 * each test ends with are the ones the running service previews as a valid
 * document on the template the catalog was captured from.
 */

import { screen, within } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { ReferenceEntry } from "../lib/editorTypes";
import { capturedReferences, control, jsonInputs, pick, renderForm } from "./formHarness";

const references = capturedReferences();
const productOfClass = (productClass: string): ReferenceEntry => {
  const found = references.product.find((p) => p.product_class === productClass);
  if (!found) throw new Error(`the captured world has no ${productClass}`);
  return found;
};
const CHANNEL = productOfClass("SinkChannelProduct");
const BANK = productOfClass("CustodianProduct");
const INSTRUMENT = references.product.find((p) => p.instrument === true)!;
/** What the existing instrument binds: its funding rail and the roles of its channel. */
const roleOf = (product: string, role: string) =>
  references.role.find((r) => r.product === product && r.id === role)?.selector as
    | { product_id?: string; agent_id?: string }
    | undefined;
const RAIL = roleOf(INSTRUMENT.id, "funding_rail_product")!.product_id!;
const ACQUIRER = roleOf(CHANNEL.id, "acquirer_product")!.product_id!;

function noJson() {
  expect(jsonInputs()).toHaveLength(0);
  expect(document.querySelectorAll(".wb-field-opaque")).toHaveLength(0);
}

/** The paths the form marks as a required money fact. */
function markedFacts(): string[] {
  return Array.from(document.querySelectorAll('[data-required-by="money-fact"]')).map(
    (el) => el.getAttribute("data-testid")!.replace(/^field-/, ""),
  );
}

async function takeUnusedIds(user: UserEvent, prefix = "") {
  await user.click(screen.getByTestId(`suggest-${prefix}vendor_id`));
  await user.click(screen.getByTestId(`suggest-${prefix}product_id`));
  await user.click(screen.getByTestId(`suggest-${prefix}pipeline_profile_id`));
}

async function fillChannelFields(user: UserEvent, prefix: string, pattern: "single_message" | "dual_message") {
  const classes = screen.getByRole("group", { name: `${prefix}accepted_instrument_classes` });
  await user.click(
    within(classes).getByLabelText(`${prefix}accepted_instrument_classes: RetailPayment-Card-Prepaid`),
  );
  await user.selectOptions(control(`${prefix}message_pattern`), pattern);
  if (pattern === "dual_message") await user.type(control(`${prefix}capture_delay_days`), "1");
  await user.click(screen.getByRole("button", { name: `Add a row to ${prefix}served_needs` }));
  await user.selectOptions(control(`${prefix}served_needs.0.geography`), "domestic");
  await user.type(control(`${prefix}served_needs.0.category`), "grocery");
  await user.selectOptions(control(`${prefix}served_needs.0.presence`), "in_person");
  await user.type(control(`${prefix}coding_table.default.mcc`), "5411");
  await user.type(control(`${prefix}coding_table.default.threeds_rate`), "0");
}

describe("criterion 27: filled in with no JSON typed", () => {
  it("create_vendor: a channel vendor, with its roles, needs and coding table", async () => {
    const { user, submit } = renderForm("create_vendor");
    noJson();
    await user.click(screen.getByTestId("suggest-vendor_id"));
    await user.type(control("vendor_label"), "New Merchants");
    await user.click(screen.getByTestId("suggest-product.product_id"));
    await user.type(control("product.product_label"), "New Card Acceptance");
    await user.selectOptions(control("product.product_class"), "SinkChannelProduct");
    // The profile of the existing channel, from the picker.
    await pick(user, "product.pipeline_profile_id", CHANNEL.profile as string);
    await fillChannelFields(user, "product.", "dual_message");

    // The roles that profile reads: the new vendor and product by id, the
    // existing acquirer from the picker.
    const addRole = async (n: number, role: string) => {
      await user.click(screen.getByRole("button", { name: "Add a key to product.entity_roles" }));
      await user.type(screen.getByLabelText(`product.entity_roles key ${n}`), role);
    };
    await addRole(1, "self_agent");
    await user.selectOptions(screen.getByLabelText("product.entity_roles.self_agent selector kind"), "vendor");
    await user.type(control("product.entity_roles.self_agent.agent_id"), "vendor_1");
    await addRole(2, "self_product");
    await user.selectOptions(screen.getByLabelText("product.entity_roles.self_product selector kind"), "product");
    await user.type(control("product.entity_roles.self_product.product_id"), "prod_1");
    await addRole(3, "acquirer_product");
    await user.selectOptions(screen.getByLabelText("product.entity_roles.acquirer_product selector kind"), "product");
    await pick(user, "product.entity_roles.acquirer_product.product_id", ACQUIRER);

    noJson();
    expect(screen.queryByTestId("operation-form-warnings")).toBeNull();
    expect(await submit()).toEqual({
      op: "create_vendor",
      args: {
        vendor_id: "vendor_1",
        vendor_label: "New Merchants",
        product: {
          product_id: "prod_1",
          product_label: "New Card Acceptance",
          product_class: "SinkChannelProduct",
          pipeline_profile_id: CHANNEL.profile,
          entity_roles: {
            self_agent: { agent_id: "vendor_1" },
            self_product: { product_id: "prod_1" },
            acquirer_product: { product_id: ACQUIRER },
          },
          accepted_instrument_classes: ["RetailPayment-Card-Prepaid"],
          message_pattern: "dual_message",
          capture_delay_days: 1,
          served_needs: [{ geography: "domestic", category: "grocery", presence: "in_person" }],
          coding_table: { default: { mcc: "5411", threeds_rate: 0 } },
        },
      },
    });
  });

  it("create_pop: banked at the existing custodian, holding the existing card, spending at the existing channel", async () => {
    const { user, submit } = renderForm("create_pop");
    noJson();
    await user.click(screen.getByTestId("suggest-pop_id"));
    await user.type(control("pop_label"), "Second Pop");
    await user.type(control("pop_count"), "1000");
    await user.type(control("daily_onboard"), "0.01");
    await user.type(control("daily_active"), "0.5");
    await user.type(control("daily_transact_amount"), "20");
    await user.type(control("refund_to_purchase_ratio"), "0");
    await user.type(control("own_funds.opening_amount"), "100");
    await user.type(control("own_funds.daily_income"), "5");
    await user.click(screen.getByRole("button", { name: "Add own_funds.custodian_product" }));
    await pick(user, "own_funds.custodian_product.product_id", BANK.id);
    // With a custodian the cash share is asked for.
    expect(screen.getByTestId("field-own_funds.cash_share")).toHaveAttribute("data-required-by", "hint");
    await user.type(control("own_funds.cash_share"), "1");

    await user.click(screen.getByRole("button", { name: "Add a row to spending_needs" }));
    await user.selectOptions(control("spending_needs.0.geography"), "domestic");
    await user.type(control("spending_needs.0.category"), "grocery");
    await user.selectOptions(control("spending_needs.0.presence"), "in_person");
    await user.type(control("spending_needs.0.share"), "1");
    await user.type(control("spending_needs.0.avg_ticket"), "25");

    await user.click(screen.getByRole("button", { name: "Add a row to product_links" }));
    await pick(user, "product_links.0.product_id", INSTRUMENT.id);
    await user.type(control("product_links.0.load_target_amount"), "50");
    await user.type(control("product_links.0.loads_per_month"), "2");
    await user.click(screen.getByRole("button", { name: "Add a row to channel_links" }));
    await pick(user, "channel_links.0.product_id", CHANNEL.id);
    await user.type(control("channel_links.0.spend_share"), "1");

    noJson();
    expect(await submit()).toEqual({
      op: "create_pop",
      args: {
        pop_id: "pop_1",
        pop_label: "Second Pop",
        pop_count: 1000,
        daily_onboard: 0.01,
        daily_active: 0.5,
        daily_transact_amount: 20,
        refund_to_purchase_ratio: 0,
        own_funds: {
          opening_amount: 100,
          daily_income: 5,
          custodian_product: { vendor_id: BANK.vendor, product_id: BANK.id },
          cash_share: 1,
        },
        spending_needs: [
          { geography: "domestic", category: "grocery", presence: "in_person", share: 1, avg_ticket: 25 },
        ],
        product_links: [
          { vendor_id: INSTRUMENT.vendor, product_id: INSTRUMENT.id, load_target_amount: 50, loads_per_month: 2 },
        ],
        channel_links: [{ vendor_id: CHANNEL.vendor, product_id: CHANNEL.id, spend_share: 1 }],
      },
    });
  });

  it("kit_prepaid_issuer: the rail and the correspondent from pickers, the three openings marked as required money facts", async () => {
    const { user, submit } = renderForm("kit_prepaid_issuer");
    noJson();
    // Marked before anything is typed, though `required` lists none of them.
    expect(markedFacts()).toEqual([
      "correspondent_product",
      "customer_funds_cash_opening_amount",
      "settlement_claim_opening_amount",
      "fee_claim_opening_amount",
    ]);
    for (const path of markedFacts()) {
      expect(screen.getByTestId(`money-fact-${path}`)).toHaveTextContent("required money fact");
    }
    expect(screen.getByTestId("operation-form-warnings")).toHaveAttribute("role", "status");
    expect(
      screen.getAllByTestId("form-warning").filter((li) => li.getAttribute("data-kind") === "money-fact"),
    ).toHaveLength(4);

    await takeUnusedIds(user);
    await pick(user, "funding_rail_product.product_id", RAIL);
    await user.click(screen.getByRole("button", { name: "Add correspondent_product" }));
    // Only custodians are offered as the correspondent.
    await pick(user, "correspondent_product.product_id", BANK.id);
    await user.type(control("customer_funds_cash_opening_amount"), "0");
    await user.type(control("settlement_claim_opening_amount"), "0");
    await user.type(control("fee_claim_opening_amount"), "0");
    // 0 is a value: nothing is left to name.
    expect(screen.queryByTestId("operation-form-warnings")).toBeNull();
    // The ids the kit reads from the draft are left empty, with the hint.
    expect(within(screen.getByTestId("field-spend_intent_id")).getByTestId("from-document")).toBeInTheDocument();

    noJson();
    const rail = references.product.find((p) => p.id === RAIL)!;
    expect(await submit()).toEqual({
      op: "kit_prepaid_issuer",
      args: {
        vendor_id: "vendor_1",
        product_id: "prod_1",
        pipeline_profile_id: "profile_1",
        funding_rail_product: { vendor_id: rail.vendor, product_id: RAIL },
        correspondent_product: { vendor_id: BANK.vendor, product_id: BANK.id },
        customer_funds_cash_opening_amount: 0,
        settlement_claim_opening_amount: 0,
        fee_claim_opening_amount: 0,
      },
    });
  });

  it("kit_channel: forwarding to ctx.instrument, chosen from the picker", async () => {
    const { user, submit } = renderForm("kit_channel");
    noJson();
    await takeUnusedIds(user);
    await fillChannelFields(user, "", "dual_message");
    // The destination is one of two alternatives: a bound role (which needs
    // its selector) or a context reference. The role shows once one is chosen.
    expect(screen.queryByLabelText("destination_role")).toBeNull();
    await user.selectOptions(screen.getByLabelText("bound role / context reference"), "context reference");
    expect(screen.queryByTestId("field-destination_selector")).toBeNull();
    await pick(user, "destination_role", "ctx.instrument");

    noJson();
    expect(await submit()).toEqual({
      op: "kit_channel",
      args: {
        vendor_id: "vendor_1",
        product_id: "prod_1",
        pipeline_profile_id: "profile_1",
        accepted_instrument_classes: ["RetailPayment-Card-Prepaid"],
        message_pattern: "dual_message",
        capture_delay_days: 1,
        served_needs: [{ geography: "domestic", category: "grocery", presence: "in_person" }],
        coding_table: { default: { mcc: "5411", threeds_rate: 0 } },
        destination_role: "ctx.instrument",
      },
    });
  });

  it("kit_four_party_card_path: four parties, the scheme settlement opening marked as a required money fact", async () => {
    const { user, submit } = renderForm("kit_four_party_card_path");
    noJson();
    expect(markedFacts()).toEqual(["scheme.settlement_opening_amount"]);
    expect(screen.getByTestId("money-fact-scheme.settlement_opening_amount")).toHaveTextContent(
      "required money fact",
    );
    expect(screen.getByTestId("operation-form-warnings")).toHaveTextContent(
      "scheme.settlement_opening_amount: required money fact (Scheme settlement container)",
    );

    for (const party of ["channel", "acquirer", "scheme", "processor"]) {
      await takeUnusedIds(user, `${party}.`);
    }
    await fillChannelFields(user, "channel.", "single_message");
    await user.type(control("scheme.settlement_opening_amount"), "0");
    expect(screen.queryByTestId("operation-form-warnings")).toBeNull();

    noJson();
    expect(await submit()).toEqual({
      op: "kit_four_party_card_path",
      args: {
        channel: {
          vendor_id: "vendor_1",
          product_id: "prod_1",
          pipeline_profile_id: "profile_1",
          accepted_instrument_classes: ["RetailPayment-Card-Prepaid"],
          message_pattern: "single_message",
          served_needs: [{ geography: "domestic", category: "grocery", presence: "in_person" }],
          coding_table: { default: { mcc: "5411", threeds_rate: 0 } },
        },
        acquirer: { vendor_id: "vendor_2", product_id: "prod_2", pipeline_profile_id: "profile_2" },
        scheme: {
          vendor_id: "vendor_3",
          product_id: "prod_3",
          pipeline_profile_id: "profile_3",
          settlement_opening_amount: 0,
        },
        processor: { vendor_id: "vendor_4", product_id: "prod_4", pipeline_profile_id: "profile_4" },
      },
    });
  });
});
