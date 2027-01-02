import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DiagnosticsList } from "../components/DiagnosticsList";
import type { Diagnostic } from "../lib/types";

const diagWithTarget: Diagnostic = {
  code: "E_LINK_TARGET_MISSING",
  message: "Pop links to unknown product",
  path: "world.pops[pop_main].product_links",
  severity: "error",
  node_id: "pop:pop_main",
};

const diagWithoutTarget: Diagnostic = {
  code: "E_METHOD_ORDER_INVALID",
  message: "agent_method_order must be ['Onboard','Transact']",
  path: "simulation.agent_method_order",
  severity: "error",
  node_id: null,
};

describe("DiagnosticsList", () => {
  it("renders an empty state when no diagnostics", () => {
    render(<DiagnosticsList diagnostics={[]} />);
    expect(screen.getByTestId("diagnostics-empty")).toBeInTheDocument();
  });

  it("each row shows the code, the message and the location of its diagnostic", () => {
    render(<DiagnosticsList diagnostics={[diagWithTarget, diagWithoutTarget]} />);
    const rows = screen.getAllByTestId("diagnostic-row");
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByTestId("diagnostic-code")).toHaveTextContent("E_LINK_TARGET_MISSING");
    expect(within(rows[0]).getByTestId("diagnostic-message")).toHaveTextContent(
      "Pop links to unknown product",
    );
    expect(within(rows[0]).getByTestId("diagnostic-location")).toHaveTextContent(
      "world.pops[pop_main].product_links",
    );
    expect(rows[0]).toHaveAttribute("data-severity", "error");
  });

  it("Open party and Show on graph call the parent with the diagnostic of their row", async () => {
    const user = userEvent.setup();
    const onOpenParty = vi.fn();
    const onShowOnGraph = vi.fn();
    render(
      <DiagnosticsList
        diagnostics={[diagWithTarget, diagWithoutTarget]}
        onOpenParty={onOpenParty}
        onShowOnGraph={onShowOnGraph}
      />,
    );
    const rows = screen.getAllByTestId("diagnostic-row");
    await user.click(within(rows[0]).getByTestId("open-party"));
    expect(onOpenParty).toHaveBeenCalledWith(diagWithTarget);
    await user.click(within(rows[0]).getByTestId("show-on-graph"));
    expect(onShowOnGraph).toHaveBeenCalledWith(diagWithTarget);
    // A press on the row itself is no action: the row is not a button.
    await user.click(rows[0]);
    expect(onOpenParty).toHaveBeenCalledTimes(1);
    expect(onShowOnGraph).toHaveBeenCalledTimes(1);
  });

  it("Open party is offered on every row; where the parent has nothing to open it is shown disabled, with the reason", async () => {
    const user = userEvent.setup();
    const onOpenParty = vi.fn();
    render(
      <DiagnosticsList
        diagnostics={[diagWithTarget, diagWithoutTarget]}
        onOpenParty={onOpenParty}
        // The second diagnostic names no party, but a config section opens for it.
        canOpenParty={(d) => d === diagWithTarget}
      />,
    );
    const rows = screen.getAllByTestId("diagnostic-row");
    expect(within(rows[0]).getByTestId("open-party")).toBeEnabled();
    expect(within(rows[0]).queryByTestId("diagnostic-no-party")).toBeNull();
    const disabled = within(rows[1]).getByTestId("open-party");
    expect(disabled).toBeDisabled();
    expect(within(rows[1]).getByTestId("diagnostic-no-party")).toHaveTextContent("names no party");
    await user.click(disabled);
    expect(onOpenParty).not.toHaveBeenCalled();
  });

  it("flags rows without a graph target with the inline hint, and offers them no Show on graph", () => {
    render(
      <DiagnosticsList
        diagnostics={[diagWithTarget, diagWithoutTarget]}
        onOpenParty={() => {}}
        onShowOnGraph={() => {}}
      />,
    );
    const rows = screen.getAllByTestId("diagnostic-row");
    expect(rows[0]).toHaveAttribute("data-has-target", "true");
    expect(within(rows[0]).getByTestId("show-on-graph")).toBeInTheDocument();
    expect(within(rows[0]).queryByTestId("diagnostic-no-target")).toBeNull();
    expect(rows[1]).toHaveAttribute("data-has-target", "false");
    expect(rows[1].textContent).toContain("no graph target");
    expect(within(rows[1]).getByTestId("diagnostic-no-target")).toBeInTheDocument();
    expect(within(rows[1]).queryByTestId("show-on-graph")).toBeNull();
  });

  it("renders the parent-supplied 'no graph target' fallback when present", () => {
    render(
      <DiagnosticsList
        diagnostics={[diagWithoutTarget]}
        noTargetFallback={{
          code: "E_METHOD_ORDER_INVALID",
          reason: "This diagnostic has no graph target",
        }}
      />,
    );
    const fb = screen.getByTestId("diagnostic-no-target-fallback");
    expect(fb).toBeInTheDocument();
    expect(fb.textContent).toContain("no graph target");
    expect(fb.textContent).toContain("E_METHOD_ORDER_INVALID");
  });

  it("highlights the focused diagnostic via data-focused", () => {
    render(<DiagnosticsList diagnostics={[diagWithTarget, diagWithoutTarget]} focusedIndex={1} />);
    const rows = screen.getAllByTestId("diagnostic-row");
    expect(rows[0]).toHaveAttribute("data-focused", "false");
    expect(rows[1]).toHaveAttribute("data-focused", "true");
  });
});
