/* Inspect payloads written by hand in the shape of the contract
 * (`GET /session/{id}/inspect`, the docstring of
 * engine/world_builder/editor/inspect.py). They exercise every field type,
 * rows, actions and the kit shape, whatever the service chooses to put in a
 * given entity's sections. The ids are those of the shipped default world;
 * the operations and arguments named in `edit` and `actions` are operations
 * of the registered catalog.
 *
 * Answers captured from the running service are in inspectCaptured.json;
 * EntityPanel.test.tsx renders both.
 */

import type {
  InspectAction,
  InspectField,
  InspectFieldEdit,
  InspectPayload,
  InspectRow,
} from "../../lib/editorTypes";

function field(
  key: string,
  label: string,
  type: string,
  value: unknown,
  extra: Partial<InspectField> = {},
): InspectField {
  return { key, label, value, type, options: null, path: "", edit: null, help: null, ...extra };
}

const edit = (op: string, arg: string, args: Record<string, unknown>): InspectFieldEdit => ({
  op,
  arg,
  args,
});

const action = (
  label: string,
  op: string,
  args: Record<string, unknown>,
  kind: string,
): InspectAction => ({ label, op, args, kind });

const row = (
  title: string,
  node_id: string | null,
  fields: InspectField[],
  actions: InspectAction[] = [],
): InspectRow => ({ title, node_id, fields, actions });

// ------------------------------------------------------------------ product

const PRODUCT_IDS = { vendor_id: "vendor_alpha", product_id: "prod_prepaid_alpha" };
const PRODUCT_PATH = "world.vendor_agents[0].products[0]";

export const productPayload: InspectPayload = {
  ok: true,
  node_id: "product:vendor_alpha/prod_prepaid_alpha",
  kind: "product",
  id: "prod_prepaid_alpha",
  title: "Alpha Prepaid Card",
  shape: {
    kit: "kit_prepaid_issuer",
    label: "Prepaid issuer",
    why: "A prepaid card product that holds balances, with a funding rail and a correspondent.",
  },
  sections: [
    {
      title: "Product",
      fields: [
        field("product_id", "Product id", "string", "prod_prepaid_alpha", {
          path: `${PRODUCT_PATH}.product_id`,
          help: "Changed with Rename, which rewrites every reference.",
        }),
        field("vendor_id", "Vendor", "ref", "vendor_alpha"),
        field("product_label", "Label", "string", "Alpha Prepaid Card", {
          path: `${PRODUCT_PATH}.product_label`,
          edit: edit("update_product", "product_label", PRODUCT_IDS),
        }),
        field("product_class", "Class", "enum", "RetailPayment-Card-Prepaid", {
          options: [
            "GenericProduct",
            "RetailPayment-Card-Prepaid",
            "SinkProduct",
            "SinkChannelProduct",
            "CustodianProduct",
          ],
        }),
        field("balance_container_ref", "Balance container", "ref", "customer_funds_container", {
          options: ["customer_funds_container", "settlement_funds_container"],
          path: `${PRODUCT_PATH}.balance_container_ref`,
          edit: edit("update_product", "balance_container_ref", PRODUCT_IDS),
        }),
        field("onboarding_friction", "Onboarding friction", "object", { min: 0.1, max: 0.25 }, {
          path: `${PRODUCT_PATH}.onboarding_friction`,
          edit: edit("update_product", "onboarding_friction", PRODUCT_IDS),
        }),
        field("pipeline_profile_id", "Pipeline profile", "ref", "prepaid_card_pipeline", {
          options: ["prepaid_card_pipeline", "funding_rail_pipeline"],
          path: `${PRODUCT_PATH}.pipeline_profile_id`,
          edit: edit("bind_pipeline_profile", "pipeline_profile_id", PRODUCT_IDS),
        }),
      ],
      rows: null,
    },
    {
      title: "Role bindings",
      fields: [
        field("default_product_role", "Default product role", "string", "product_role", {
          edit: edit("set_default_product_role", "default_product_role", PRODUCT_IDS),
        }),
      ],
      rows: [
        row(
          "scheme_access_product",
          "product:vendor_scheme/prod_scheme_access",
          [
            field("selector", "Selector", "object", { product_id: "prod_scheme_access" }, {
              edit: edit("set_role_binding", "selector", {
                ...PRODUCT_IDS,
                role: "scheme_access_product",
              }),
            }),
          ],
          [
            action(
              "Clear binding",
              "clear_role_binding",
              { ...PRODUCT_IDS, role: "scheme_access_product" },
              "delete",
            ),
          ],
        ),
        row("self_agent", "vendor:vendor_alpha", [
          field("selector", "Selector", "object", { agent_id: "vendor_alpha" }, {
            edit: edit("set_role_binding", "selector", { ...PRODUCT_IDS, role: "self_agent" }),
          }),
        ]),
      ],
    },
    {
      title: "Container openings",
      fields: [],
      rows: [
        row("customer_funds_cash_container", null, [
          field("opening_amount", "Opening amount", "money", { amount: 0, currency: "USD" }, {
            edit: edit("set_container_opening", "opening_amount", {
              ...PRODUCT_IDS,
              container_ref: "customer_funds_cash_container",
            }),
          }),
        ]),
      ],
    },
    { title: "Deposit openings", fields: [], rows: [] },
  ],
  actions: [
    action("Rename", "rename_product", PRODUCT_IDS, "rename"),
    action("Clone", "clone_product", PRODUCT_IDS, "clone"),
    action("Delete", "delete_product", PRODUCT_IDS, "delete"),
    action("Link a Pop", "create_product_link", PRODUCT_IDS, "create"),
  ],
  raw: {
    vendor_id: "vendor_alpha",
    product_class: "RetailPayment-Card-Prepaid",
    pipeline_profile_id: "prepaid_card_pipeline",
  },
};

// ---------------------------------------------------------------------- pop

const POP_IDS = { pop_id: "pop_main" };

const need = (geography: string, category: string, presence: string, share: number, ticket: number) =>
  row(`${geography} / ${category} / ${presence}`, null, [
    field("share", "Share", "number", share, {
      edit: edit("update_spending_need", "share", { ...POP_IDS, geography, category, presence }),
    }),
    field("avg_ticket", "Average ticket", "money", { amount: ticket, currency: "USD" }, {
      edit: edit("update_spending_need", "avg_ticket", { ...POP_IDS, geography, category, presence }),
    }),
  ]);

const productLink = (vendor_id: string, product_id: string, target: number) => {
  const ids = { ...POP_IDS, vendor_id, product_id };
  return row(
    `${vendor_id}/${product_id}`,
    `product:${vendor_id}/${product_id}`,
    [
      field("known", "Known", "boolean", true, { edit: edit("update_product_link", "known", ids) }),
      field("onboarded_count", "Onboarded", "integer", 0, {
        edit: edit("update_product_link", "onboarded_count", ids),
      }),
      field("load_target_amount", "Load target", "money", { amount: target, currency: "USD" }, {
        edit: edit("update_product_link", "load_target_amount", ids),
      }),
      field("loads_per_month", "Loads per month", "number", 2, {
        edit: edit("update_product_link", "loads_per_month", ids),
      }),
    ],
    [action("Remove link", "delete_product_link", ids, "delete")],
  );
};

export const popPayload: InspectPayload = {
  ok: true,
  node_id: "pop:pop_main",
  kind: "pop",
  id: "pop_main",
  title: "Main Pop Segment",
  shape: {
    kit: "kit_bank_pop",
    label: "Banked Pop",
    why: "Own funds are bound to a custodian with a cash share below 1.",
  },
  sections: [
    {
      title: "Pop",
      fields: [
        field("pop_id", "Pop id", "string", "pop_main"),
        field("pop_label", "Label", "string", "Main Pop Segment", {
          edit: edit("update_pop", "pop_label", POP_IDS),
        }),
        field("pop_count", "Population", "integer", 10000, {
          edit: edit("update_pop", "pop_count", POP_IDS),
        }),
        field("daily_onboard", "Daily onboard", "number", 0.05, {
          edit: edit("update_pop", "daily_onboard", POP_IDS),
          help: "Share of the Pop that applies each tick, between 0 and 1.",
        }),
        field("daily_transact_amount", "Daily spend", "money", { amount: 22.5, currency: "USD" }, {
          edit: edit("update_pop", "daily_transact_amount", POP_IDS),
        }),
        field("region_id", "Region", "ref", null, {
          options: ["region_home", "region_abroad"],
          edit: edit("update_pop", "region_id", POP_IDS),
        }),
      ],
      rows: null,
    },
    {
      title: "Own funds",
      fields: [
        field("opening_amount", "Opening amount", "money", { amount: 200, currency: "USD" }, {
          edit: edit("set_own_funds", "opening_amount", POP_IDS),
        }),
        field("daily_income", "Daily income", "money", 30, {
          edit: edit("set_own_funds", "daily_income", POP_IDS),
        }),
        field("cash_share", "Cash share", "number", 0.2, {
          edit: edit("set_own_funds", "cash_share", POP_IDS),
        }),
        field(
          "custodian_product",
          "Custodian",
          "object",
          { vendor_id: "vendor_proto_bank", product_id: "prod_proto_bank_deposits" },
        ),
        field("claim_ref", "Claim", "string", "own_funds"),
      ],
      rows: null,
    },
    {
      title: "Spending needs",
      fields: [],
      rows: [
        need("domestic", "grocery", "in_person", 0.4, 18),
        need("domestic", "fnb", "in_person", 0.25, 12),
        need("domestic", "shopping", "e_com", 0.2, 45),
        need("overseas", "travel", "in_person", 0.15, 120),
      ],
    },
    {
      title: "Product links",
      fields: [],
      rows: [
        productLink("vendor_alpha", "prod_prepaid_alpha", 200),
        productLink("vendor_beta", "prod_prepaid_beta", 120),
      ],
    },
  ],
  actions: [
    action("Rename", "rename_pop", POP_IDS, "rename"),
    action("Clone", "clone_pop", POP_IDS, "clone"),
    action("Delete", "delete_pop", POP_IDS, "delete"),
    action("Add a spending need", "create_spending_need", POP_IDS, "create"),
    action("Attach an instrument", "kit_attach_instrument", POP_IDS, "kit"),
  ],
  raw: { pop_count: 10000, region_id: null },
};

// ---------------------------------------------------------------------- fee

const FEE_IDS = { pipeline_profile_id: "scheme_access_pipeline", fee_id: "fee_scheme_access" };
const DATE_POLICIES = ["same_day", "next_working_day_plus_x", "next_month_day_plus_x"];

export const feePayload: InspectPayload = {
  ok: true,
  node_id: "pv:scheme_access_pipeline:fee:fee_scheme_access",
  kind: "pv_fee",
  id: "fee_scheme_access",
  title: "fee_scheme_access",
  shape: null,
  sections: [
    {
      title: "Fee",
      fields: [
        field("fee_id", "Fee id", "string", "fee_scheme_access"),
        field("pipeline_profile_id", "Profile", "ref", "scheme_access_pipeline"),
        field("trigger_ids", "Triggers", "list", ["Purchase-Clearing-Scheme"], {
          edit: edit("update_fee", "trigger_ids", FEE_IDS),
        }),
        field("non_payable_statement", "Statement only", "boolean", false, {
          edit: edit("update_fee", "non_payable_statement", FEE_IDS),
        }),
      ],
      rows: null,
    },
    {
      title: "Parties",
      fields: [
        field("beneficiary_role", "Beneficiary", "ref", "self_agent", {
          options: ["self_agent", "self_product"],
          edit: edit("set_fee_parties", "beneficiary_role", FEE_IDS),
        }),
        field("payer_role", "Payer", "string", "ctx.instrument", {
          edit: edit("set_fee_parties", "payer_role", FEE_IDS),
        }),
      ],
      rows: null,
    },
    {
      title: "Price",
      fields: [
        field("amount_percentage", "Percentage of amount", "number", 0.0015, {
          edit: edit("set_fee_price", "amount_percentage", FEE_IDS),
        }),
        field("count_cost", "Cost per count", "object", null, {
          edit: edit("set_fee_price", "count_cost", FEE_IDS),
        }),
        field("formula_ref", "Formula", "string", null, {
          edit: edit("set_fee_price", "formula_ref", FEE_IDS),
        }),
      ],
      rows: null,
    },
    {
      title: "Payment terms",
      fields: [
        field("settlement_value_date_policy", "Settlement date", "enum", "next_month_day_plus_x", {
          options: DATE_POLICIES,
          edit: edit("set_payment_terms", "settlement_value_date_policy", FEE_IDS),
        }),
        field("settlement_value_date_offset_days", "Settlement offset (days)", "integer", 5, {
          edit: edit("set_payment_terms", "settlement_value_date_offset_days", FEE_IDS),
        }),
      ],
      rows: null,
    },
    {
      title: "Non-payment sequence",
      fields: [],
      rows: [
        row("penalty", null, [
          field("date_offset_days", "After (days)", "integer", 30),
          field("amount_percentage", "Interest", "number", 0.1),
          field("continue_while_unpaid", "Recurring", "boolean", true),
        ]),
        row("disable_tx", null, [field("date_offset_days", "After (days)", "integer", 20)]),
      ],
    },
  ],
  actions: [
    action("Rename", "rename_fee", FEE_IDS, "rename"),
    action("Delete", "delete_fee", FEE_IDS, "delete"),
    action("Add a non-payment step", "add_non_payment_step", FEE_IDS, "create"),
  ],
  raw: { beneficiary_role: "self_agent", payer_role: "ctx.instrument", amount_percentage: 0.0015 },
};

// ------------------------------------------------------------------ profile

const PROFILE_IDS = { pipeline_profile_id: "scheme_access_pipeline" };

export const profilePayload: InspectPayload = {
  ok: true,
  node_id: "pipeline_profile:scheme_access_pipeline",
  kind: "pipeline_profile",
  id: "scheme_access_pipeline",
  title: "scheme_access_pipeline",
  shape: {
    kit: "kit_path_sink",
    label: "Path sink",
    why: "Forwards its incoming intents to one destination role.",
  },
  sections: [
    {
      title: "Profile",
      fields: [
        field("pipeline_profile_id", "Profile id", "string", "scheme_access_pipeline"),
        field("bound_products", "Bound by", "list", ["vendor_scheme/prod_scheme_access"]),
      ],
      rows: null,
    },
    {
      title: "Intents",
      fields: [],
      rows: [
        row(
          "Purchase-Clearing-Scheme",
          "pv:scheme_access_pipeline:intent:Purchase-Clearing-Scheme",
          [field("destinations", "Destinations", "integer", 1)],
          [
            action(
              "Delete intent",
              "delete_intent",
              { ...PROFILE_IDS, intent_id: "Purchase-Clearing-Scheme" },
              "delete",
            ),
          ],
        ),
      ],
    },
    {
      title: "Fees",
      fields: [],
      rows: [
        row("fee_scheme_access", "pv:scheme_access_pipeline:fee:fee_scheme_access", [
          field("amount_percentage", "Percentage of amount", "number", 0.0015),
          field("beneficiary_role", "Beneficiary", "ref", "self_agent"),
        ]),
      ],
    },
    {
      title: "Ledgers",
      fields: [],
      rows: [
        row("scheme_fee_receivable", "pv:scheme_access_pipeline:ledger:scheme_fee_receivable", [
          field(
            "path_pattern",
            "Path",
            "string",
            "[Receivables][{self_product}][From-{ctx.instrument}]",
            {
              edit: edit("update_ledger", "path_pattern", {
                ...PROFILE_IDS,
                ledger_ref: "scheme_fee_receivable",
              }),
            },
          ),
        ]),
      ],
    },
  ],
  actions: [
    action("Rename", "rename_profile", PROFILE_IDS, "rename"),
    action("Clone", "clone_profile", PROFILE_IDS, "clone"),
    action("Delete", "delete_profile", PROFILE_IDS, "delete"),
    action("Add an intent", "add_intent", PROFILE_IDS, "create"),
    action("Add a fee", "add_fee", PROFILE_IDS, "create"),
  ],
  raw: { transaction_intent_count: 4, fee_sequence_count: 1, settlement_demand_sequence_count: 0 },
};

// --------------------------------------------------------------------- link

export const linkPayload: InspectPayload = {
  ok: true,
  node_id: "",
  kind: "product_link",
  id: "pop_main -> vendor_alpha/prod_prepaid_alpha",
  title: "pop_main holds prod_prepaid_alpha",
  shape: {
    kit: "kit_attach_instrument",
    label: "Instrument held",
    why: "A product link from a Pop to an instrument.",
  },
  sections: [
    {
      title: "Product link",
      fields: productLink("vendor_alpha", "prod_prepaid_alpha", 200).fields,
      rows: null,
    },
  ],
  actions: [
    action(
      "Remove link",
      "delete_product_link",
      { ...POP_IDS, vendor_id: "vendor_alpha", product_id: "prod_prepaid_alpha" },
      "delete",
    ),
  ],
  raw: { known: true, onboarded_count: 0 },
};

/** A deep copy, so a test cannot change a payload for the next one. */
export function contract<T>(payload: T): T {
  return JSON.parse(JSON.stringify(payload)) as T;
}
