import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { DetailsPane } from "../components/DetailsPane";

describe("DetailsPane", () => {
  it("shows empty state when no target", () => {
    render(<DetailsPane target={null} />);
    expect(screen.getByTestId("details-empty")).toBeInTheDocument();
  });

  it("renders id/kind/label for a node target and keeps the raw payload in a collapsed block", () => {
    render(
      <DetailsPane
        target={{
          kind: "node",
          node: {
            id: "product:vendor_alpha/prod_prepaid_alpha",
            kind: "product",
            label: "Alpha Prepaid Card",
            attrs: { product_class: "RetailPayment-Card-Prepaid", vendor_id: "vendor_alpha" },
          },
        }}
      />,
    );
    expect(screen.getByTestId("details-id")).toHaveTextContent(
      "product:vendor_alpha/prod_prepaid_alpha",
    );
    expect(screen.getByTestId("details-kind")).toHaveTextContent("product");
    expect(screen.getByTestId("details-label")).toHaveTextContent("Alpha Prepaid Card");
    // The raw payload is still in the pane, as a secondary view.
    const attrs = screen.getByTestId("details-attrs");
    expect(attrs.textContent).toContain("RetailPayment-Card-Prepaid");
    expect(attrs.textContent).toContain("vendor_alpha");
    expect(attrs.closest("details")).toBe(screen.getByTestId("details-raw"));
  });

  it("the raw analysis payload is collapsed by default and is not the main content (ADR-0012 decision 21)", async () => {
    const user = userEvent.setup();
    render(
      <DetailsPane
        target={{
          kind: "node",
          node: {
            id: "product:V/P",
            kind: "product",
            label: "P",
            attrs: {
              vendor_id: "V",
              product_class: "SinkProduct",
              pipeline_profile_id: "acquiring_pipeline",
            },
          },
        }}
      />,
    );
    const raw = screen.getByTestId("details-raw");
    expect(raw.tagName).toBe("DETAILS");
    expect(raw).not.toHaveAttribute("open");
    expect(within(raw).getByText("Raw analysis payload")).toBeVisible();
    expect(screen.getByTestId("details-attrs")).not.toBeVisible();
    // No "attrs" heading and no JSON outside the collapsed block.
    expect(screen.queryByText("attrs")).toBeNull();
    const pane = screen.getByTestId("details-pane");
    const outside = pane.cloneNode(true) as HTMLElement;
    outside.querySelector("details")!.remove();
    expect(outside.textContent).not.toContain('"product_class"');
    expect(outside.textContent).not.toContain("{");
    // The labeled fields are the main content, and they are visible.
    const summary = screen.getByTestId("kind-summary-product");
    expect(summary).toBeVisible();
    expect(within(summary).getByText("class")).toBeVisible();
    expect(within(summary).getByText("SinkProduct")).toBeVisible();
    expect(within(summary).getByText("acquiring_pipeline")).toBeVisible();
    // The author may still open the raw view.
    await user.click(within(raw).getByText("Raw analysis payload"));
    expect(raw).toHaveAttribute("open");
    expect(screen.getByTestId("details-attrs")).toBeVisible();
  });

  it("labels every attribute of a node kind that has no summary of its own", () => {
    render(
      <DetailsPane
        target={{
          kind: "node",
          node: {
            id: "calendar:cal_default",
            kind: "calendar",
            label: "cal_default",
            attrs: {
              weekend_profile: "sat_sun",
              holiday_source_policy: "local_only",
              non_working_overrides: ["2026-01-01", "2026-12-25"],
              holiday_sources: { local_file: { enabled: true } },
              label: null,
            },
          },
        }}
      />,
    );
    const fields = screen.getByTestId("details-fields");
    const rows = within(fields).getAllByTestId("details-field");
    expect(rows.map((r) => r.getAttribute("data-key"))).toEqual([
      "weekend_profile",
      "holiday_source_policy",
      "non_working_overrides",
      "holiday_sources",
      "label",
    ]);
    expect(rows[0]).toHaveTextContent("weekend_profile");
    expect(rows[0]).toHaveTextContent("sat_sun");
    // Lists and objects read as text, not as JSON.
    expect(rows[2]).toHaveTextContent("2026-01-01, 2026-12-25");
    expect(rows[3].textContent).not.toContain("{");
    expect(rows[3]).toHaveTextContent("enabled: yes");
    expect(rows[4]).toHaveTextContent("—");
    expect(screen.getByTestId("details-raw")).not.toHaveAttribute("open");
  });

  it("shows no fields block for a node without attributes", () => {
    render(
      <DetailsPane
        target={{ kind: "node", node: { id: "region:r", kind: "region", label: "r", attrs: {} } }}
      />,
    );
    expect(screen.queryByTestId("details-fields")).toBeNull();
    expect(screen.getByTestId("details-raw")).not.toHaveAttribute("open");
  });

  it("labels the attributes of an edge and collapses its raw payload", () => {
    render(
      <DetailsPane
        target={{
          kind: "edge",
          edge: {
            source: "pop:pop_main",
            target: "product:vendor_alpha/prod_prepaid_alpha",
            kind: "linked_to",
            attrs: { known: true, onboarded_count: 0 },
          },
        }}
      />,
    );
    const rows = within(screen.getByTestId("details-fields")).getAllByTestId("details-field");
    expect(rows.map((r) => r.textContent)).toEqual(["knownyes", "onboarded_count0"]);
    const raw = screen.getByTestId("details-raw");
    expect(raw).not.toHaveAttribute("open");
    expect(screen.getByTestId("details-attrs")).not.toBeVisible();
    expect(screen.getByTestId("details-attrs").textContent).toContain('"onboarded_count": 0');
  });

  it("with connectionsOnly a node shows its connections and leaves the fields to the entity pane", () => {
    render(
      <DetailsPane
        connectionsOnly
        target={{
          kind: "node",
          node: {
            id: "product:V/P",
            kind: "product",
            label: "P",
            attrs: { vendor_id: "V", product_class: "SinkProduct" },
          },
        }}
        edges={[{ source: "vendor:V", target: "product:V/P", kind: "owns", attrs: {} }]}
      />,
    );
    expect(screen.getByTestId("details-pane")).toHaveAttribute("data-connections-only", "true");
    expect(screen.getAllByTestId("related-edge-row")).toHaveLength(1);
    expect(screen.queryByTestId("details-label")).toBeNull();
    expect(screen.queryByTestId("kind-summary-product")).toBeNull();
    expect(screen.queryByTestId("details-raw")).toBeNull();
    expect(screen.queryByTestId("details-attrs")).toBeNull();
  });

  it("with connectionsOnly an edge shows its two ends, and the cross-pipeline jump when it is one", async () => {
    const user = userEvent.setup();
    const clicked: string[] = [];
    const { rerender } = render(
      <DetailsPane
        connectionsOnly
        onRelatedNodeClick={(id) => clicked.push(id)}
        target={{
          kind: "edge",
          edge: { source: "pop:POP", target: "product:V/P", kind: "linked_to", attrs: { known: true } },
        }}
      />,
    );
    expect(screen.getByTestId("details-pane")).toHaveAttribute("data-connections-only", "true");
    expect(screen.getByTestId("edge-source-link")).toHaveTextContent("pop:POP");
    expect(screen.getByTestId("edge-target-link")).toHaveTextContent("product:V/P");
    await user.click(screen.getByTestId("edge-target-link"));
    expect(clicked).toEqual(["product:V/P"]);
    // The fields and the raw payload of the edge are the entity pane's.
    expect(screen.queryByTestId("details-id")).toBeNull();
    expect(screen.queryByTestId("details-fields")).toBeNull();
    expect(screen.queryByTestId("details-raw")).toBeNull();

    rerender(
      <DetailsPane
        connectionsOnly
        target={{
          kind: "edge",
          edge: {
            source: "pv:a:outgoing:X",
            target: "pv:b:fee:f",
            kind: "pv_cross_pipeline",
            attrs: { trigger_id: "X", target_profile_id: "b", target_node_id: "pv:b:fee:f" },
          },
        }}
      />,
    );
    expect(screen.getByTestId("kind-summary-cross-pipeline")).toBeInTheDocument();
    expect(screen.getByTestId("cross-target-link")).toHaveTextContent("pv:b:fee:f");
    expect(screen.queryByTestId("details-raw")).toBeNull();
  });

  it("renders source/target/kind for an edge target", () => {
    render(
      <DetailsPane
        target={{
          kind: "edge",
          edge: {
            source: "pop:pop_main",
            target: "product:vendor_alpha/prod_prepaid_alpha",
            kind: "linked_to",
            attrs: { known: true, onboarded_count: 0 },
          },
        }}
      />,
    );
    expect(screen.getByTestId("details-kind")).toHaveTextContent("linked_to");
    const id = screen.getByTestId("details-id");
    expect(id.textContent).toContain("pop:pop_main");
    expect(id.textContent).toContain("product:vendor_alpha/prod_prepaid_alpha");
  });

  it("renders kind-specific summary card for product nodes", () => {
    render(
      <DetailsPane
        target={{
          kind: "node",
          node: {
            id: "product:V/P",
            kind: "product",
            label: "P",
            attrs: {
              vendor_id: "V",
              product_class: "RetailPayment-Card-Prepaid",
              pipeline_profile_id: "prepaid_card_pipeline",
            },
          },
        }}
      />,
    );
    const summary = screen.getByTestId("kind-summary-product");
    expect(summary.textContent).toContain("V");
    expect(summary.textContent).toContain("RetailPayment-Card-Prepaid");
    expect(summary.textContent).toContain("prepaid_card_pipeline");
  });

  it("renders kind-specific summary card for fee stage nodes", () => {
    render(
      <DetailsPane
        target={{
          kind: "node",
          node: {
            id: "pv:scheme_access_pipeline:fee:fee_scheme_access",
            kind: "pv_fee",
            label: "fee_scheme_access",
            attrs: {
              beneficiary_role: "self_agent",
              payer_role: "payer_role",
              amount_percentage: 0.0015,
              non_payable_statement: false,
              settlement_value_date_policy: "next_month_day_plus_x",
              settlement_value_date_offset_days: 5,
            },
          },
        }}
      />,
    );
    const summary = screen.getByTestId("kind-summary-fee");
    expect(summary.textContent).toContain("self_agent");
    expect(summary.textContent).toContain("0.0015");
    expect(summary.textContent).toContain("next_month_day_plus_x");
    expect(summary.textContent).toContain("+5d");
  });

  it("renders posting-rule lineage fields for pv_posting nodes", () => {
    render(
      <DetailsPane
        target={{
          kind: "node",
          node: {
            id: "pv:prepaid_card_pipeline:posting:0",
            kind: "pv_posting",
            label: "Transact-Purchase-Clearing → posting",
            attrs: {
              trigger_id: "Transact-Purchase-Clearing",
              source_ledger_ref: "customer_funds",
              destination_ledger_ref: "settlement_funds",
              amount_basis: "transaction_intent_amount",
              value_date_policy: "next_working_day_plus_x",
              value_date_offset_days: 0,
              profile_id: "prepaid_card_pipeline",
              rule_index: 0,
            },
          },
        }}
      />,
    );
    const summary = screen.getByTestId("kind-summary-posting");
    expect(summary.textContent).toContain("Transact-Purchase-Clearing");
    expect(summary.textContent).toContain("customer_funds");
    expect(summary.textContent).toContain("settlement_funds");
    expect(summary.textContent).toContain("next_working_day_plus_x");
    expect(summary.textContent).toContain("prepaid_card_pipeline");
  });

  it("renders transfer-rule lineage fields for pv_transfer nodes", () => {
    render(
      <DetailsPane
        target={{
          kind: "node",
          node: {
            id: "pv:prepaid_card_pipeline:transfer:0",
            kind: "pv_transfer",
            label: "Transact-Purchase-Clearing → transfer",
            attrs: {
              trigger_id: "Transact-Purchase-Clearing",
              source_container_ref: "customer_funds_container",
              destination_container_ref: "settlement_funds_container",
              amount_basis: "transaction_intent_amount",
              value_date_policy: "next_working_day_plus_x",
              value_date_offset_days: 0,
              profile_id: "prepaid_card_pipeline",
              rule_index: 0,
            },
          },
        }}
      />,
    );
    const summary = screen.getByTestId("kind-summary-transfer");
    expect(summary.textContent).toContain("customer_funds_container");
    expect(summary.textContent).toContain("settlement_funds_container");
    expect(summary.textContent).toContain("Transact-Purchase-Clearing");
    expect(summary.textContent).toContain("next_working_day_plus_x");
  });

  it("renders cross-pipeline navigation metadata for pv_cross_pipeline edges", () => {
    render(
      <DetailsPane
        target={{
          kind: "edge",
          edge: {
            source: "pv:prepaid_card_pipeline:outgoing:Transact-Purchase-Clearing-Scheme",
            target: "pv:scheme_access_pipeline:fee:fee_scheme_access",
            kind: "pv_cross_pipeline",
            attrs: {
              trigger_id: "Transact-Purchase-Clearing-Scheme",
              source_profile_id: "prepaid_card_pipeline",
              target_profile_id: "scheme_access_pipeline",
              target_instance_id: "vendor_scheme/prod_scheme_access",
              target_node_id: "pv:scheme_access_pipeline:fee:fee_scheme_access",
            },
          },
        }}
      />,
    );
    const summary = screen.getByTestId("kind-summary-cross-pipeline");
    expect(summary.textContent).toContain("scheme_access_pipeline");
    expect(summary.textContent).toContain("vendor_scheme/prod_scheme_access");
    expect(summary.textContent).toContain("Transact-Purchase-Clearing-Scheme");
  });

  it("lists incoming + outgoing edges for the selected node", () => {
    render(
      <DetailsPane
        target={{
          kind: "node",
          node: {
            id: "product:V/P",
            kind: "product",
            label: "P",
            attrs: {},
          },
        }}
        edges={[
          { source: "vendor:V", target: "product:V/P", kind: "owns", attrs: {} },
          { source: "pop:POP", target: "product:V/P", kind: "linked_to", attrs: {} },
          { source: "product:V/P", target: "pipeline_profile:PRO", kind: "binds_profile", attrs: {} },
        ]}
      />,
    );
    const rows = screen.getAllByTestId("related-edge-row");
    expect(rows.length).toBe(3);
    const directions = rows.map((r) => r.getAttribute("data-direction"));
    expect(directions).toContain("in");
    expect(directions).toContain("out");
  });
});
