/* The parts the views of chapter 104 are made of, one by one: the section
 * navigator with its entries, the chosen kit of the catalogue, the kit form
 * as a part of a view, the fields of a config section, the tabs and the
 * layout rule. The views as a page are tested in App.views.test.tsx.
 */

import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EntityPanel } from "../components/EntityPanel";
import { KitMenu } from "../components/KitMenu";
import { OperationForm } from "../components/OperationForm";
import { SectionNav } from "../components/SectionNav";
import type { Catalog, SessionState } from "../lib/editorTypes";
import type { GroupState } from "../lib/formState";
import type { AnalysisReport } from "../lib/types";
import { sectionNodeId, sectionOfPath, sectionPayload } from "../views/sectionFields";
import { layoutForWidth, useViewLayout } from "../views/useViewLayout";
import { ViewTabs } from "../views/ViewTabs";
import { VIEWS } from "../views/viewTypes";
import { partiesOf, sectionNote } from "../views/WorldView";
import { captured, installFetch } from "./editorHarness";
import { capturedCatalog, entryOf } from "./formHarness";
import { setPageWidth } from "./viewHarness";

afterEach(() => {
  vi.restoreAllMocks();
  setPageWidth(1024);
});

describe("SectionNav: the entities of a section under it", () => {
  const ENTRIES = {
    pipeline: [
      { id: "pipeline_profile:card", label: "card", kind: "pipeline_profile" },
      { id: "pipeline_profile:rail", label: "rail", kind: "pipeline_profile" },
    ],
    regions: [{ id: "region:home", label: "Home", kind: "region" }],
  };

  it("lists them under their section, marks the selected one, and selects on a press", async () => {
    const user = userEvent.setup();
    const onSelectEntry = vi.fn();
    const onSelect = vi.fn();
    render(
      <SectionNav
        active={null}
        onSelect={onSelect}
        counts={{}}
        totals={{ nodes: 3, diagnostics: 0 }}
        entries={ENTRIES}
        selectedEntryId="pipeline_profile:rail"
        onSelectEntry={onSelectEntry}
      />,
    );
    const profiles = within(screen.getByTestId("section-entries-pipeline")).getAllByTestId("world-item");
    expect(profiles.map((item) => [item.getAttribute("data-node-id"), item.textContent])).toEqual([
      ["pipeline_profile:card", "card"],
      ["pipeline_profile:rail", "rail"],
    ]);
    expect(profiles.map((item) => item.getAttribute("data-selected"))).toEqual(["false", "true"]);
    expect(profiles[0]).toHaveAttribute("data-kind", "pipeline_profile");
    // A section with no entity of its own has no list.
    expect(screen.queryByTestId("section-entries-scenario")).toBeNull();
    await user.click(within(screen.getByTestId("section-entries-regions")).getByTestId("world-item"));
    expect(onSelectEntry).toHaveBeenCalledWith("region:home");
    // An entry is not the section: the section was not selected by it.
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("without a way to select one it lists none", () => {
    render(
      <SectionNav
        active={null}
        onSelect={() => {}}
        counts={{}}
        totals={{ nodes: 0, diagnostics: 0 }}
        entries={ENTRIES}
      />,
    );
    expect(screen.queryByTestId("world-item")).toBeNull();
  });
});

describe("KitMenu: the kit whose form is open", () => {
  it("is marked in the catalogue, and no other is", () => {
    const catalog = capturedCatalog();
    const chosen = catalog.kits[1].name;
    const { rerender } = render(
      <KitMenu catalog={catalog} mode="edit" onOpenOperation={vi.fn()} chosen={chosen} />,
    );
    const items = screen.getAllByTestId("kit-item");
    expect(items.filter((li) => li.getAttribute("data-chosen") === "true").map((li) => li.getAttribute("data-kit"))).toEqual([
      chosen,
    ]);
    expect(
      screen.getAllByTestId("kit-apply").filter((b) => b.getAttribute("aria-pressed") === "true"),
    ).toHaveLength(1);
    rerender(<KitMenu catalog={catalog} mode="edit" onOpenOperation={vi.fn()} />);
    expect(
      screen.getAllByTestId("kit-item").filter((li) => li.getAttribute("data-chosen") === "true"),
    ).toHaveLength(0);
  });
});

describe("OperationForm as a part of a view (the kit form of Kits)", () => {
  const entry = entryOf("kit_attach_channel");

  it("says how it is presented: a dialog by default, inline when the view asks", () => {
    const { rerender } = render(<OperationForm entry={entry} onSubmit={vi.fn()} />);
    expect(screen.getByTestId("operation-form")).toHaveAttribute("data-presentation", "dialog");
    expect(screen.getByTestId("operation-form")).not.toHaveClass("wb-opform-inline");
    rerender(<OperationForm entry={entry} onSubmit={vi.fn()} presentation="inline" />);
    expect(screen.getByTestId("operation-form")).toHaveAttribute("data-presentation", "inline");
    expect(screen.getByTestId("operation-form")).toHaveClass("wb-opform-inline");
    // Inline or not, the actions are outside the scrolling region.
    expect(
      screen.getByTestId("operation-form-scroll").contains(screen.getByTestId("operation-form-submit")),
    ).toBe(false);
  });

  it("tells every state of its fields, and a form that starts from a saved state shows what was typed", async () => {
    const user = userEvent.setup();
    let saved: GroupState | null = null;
    const first = render(
      <OperationForm entry={entry} onSubmit={vi.fn()} onStateChange={(state) => (saved = state)} />,
    );
    // The state as opened is told too.
    expect(saved).not.toBeNull();
    await user.type(screen.getByTestId("arg-pop_id"), "pop_main");
    await user.type(screen.getByTestId("arg-spend_share"), "0.75");
    first.unmount();

    // The form is put on the page again: what was typed is there, whatever
    // the values it would start from.
    const onSubmit = vi.fn();
    render(
      <OperationForm
        entry={entry}
        initialValues={{ pop_id: "another_pop" }}
        savedState={saved}
        onSubmit={onSubmit}
      />,
    );
    expect(screen.getByTestId("arg-pop_id")).toHaveValue("pop_main");
    expect(screen.getByTestId("arg-spend_share")).toHaveValue("0.75");
    await user.type(screen.getByTestId("arg-product_id"), "prod_card_acceptance");
    await user.click(screen.getByTestId("operation-form-submit"));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      op: "kit_attach_channel",
      args: { pop_id: "pop_main", spend_share: 0.75 },
    });
  });

  it("without a saved state it starts from the values it is given", () => {
    render(
      <OperationForm entry={entry} initialValues={{ pop_id: "pop_given" }} savedState={null} onSubmit={vi.fn()} />,
    );
    expect(screen.getByTestId("arg-pop_id")).toHaveValue("pop_given");
  });
});

describe("the fields of a config section (views/sectionFields.ts)", () => {
  const catalog: Catalog = captured.catalog().body;
  const document_ = captured.openValid().body.document.parsed as Record<string, unknown>;

  it("one labeled field per key of the section, with its document path", () => {
    const payload = sectionPayload("simulation", document_, catalog)!;
    expect(payload.node_id).toBe("section:simulation");
    expect(payload.kind).toBe("config_section");
    expect(payload.title).toBe("Simulation");
    const fields = payload.sections[0].fields;
    const simulation = document_.simulation as Record<string, unknown>;
    expect(fields.map((f) => f.key)).toEqual(Object.keys(simulation));
    const tick = fields.find((f) => f.key === "tick_wall_clock_base_ms")!;
    expect(tick).toMatchObject({
      label: "Tick wall clock base ms",
      value: simulation.tick_wall_clock_base_ms,
      type: "integer",
      path: "simulation.tick_wall_clock_base_ms",
    });
    expect(payload.raw).toEqual(simulation);
  });

  it("a key is editable only when the section's operation of the catalog takes it as an argument", () => {
    const payload = sectionPayload("simulation", document_, catalog)!;
    const declared = Object.keys(
      catalog.operations.find((e) => e.name === "set_simulation")!.arguments.properties,
    );
    for (const field of payload.sections[0].fields) {
      if (declared.includes(field.key)) {
        expect(field.edit).toEqual({ op: "set_simulation", arg: field.key, args: {} });
      } else {
        expect(field.edit).toBeNull();
      }
    }
    // `agent_method_order` is fixed by the spec: the operation does not take it.
    expect(payload.sections[0].fields.find((f) => f.key === "agent_method_order")!.edit).toBeNull();
    // The operation's own form is offered as an action.
    expect(payload.actions.map((a) => a.op)).toEqual(["set_simulation"]);
  });

  it("names no operation the catalog does not have, and none without a catalog", () => {
    const without = { ...catalog, operations: catalog.operations.filter((e) => e.name !== "set_simulation") };
    for (const c of [without, null]) {
      const payload = sectionPayload("simulation", document_, c)!;
      expect(payload.sections[0].fields.every((f) => f.edit === null)).toBe(true);
      expect(payload.actions).toEqual([]);
    }
  });

  it("the parties of a section are not a field of it; a section the draft lacks, or holds as a list, has no fields", () => {
    // A world that authors Market At Large beside its vendors and Pops: the
    // one field is `mal`.
    const authored = document_.world as Record<string, unknown>;
    const withMal = { ...document_, world: { ...authored, mal: { mal_id: "MARKET" } } };
    const world = sectionPayload("world", withMal, catalog)!;
    expect(world.sections[0].fields.map((f) => f.key)).toEqual(["mal"]);
    expect(sectionPayload("money", document_, catalog)).toBeNull();
    expect(sectionPayload("calendars", { calendars: [{ calendar_id: "c" }] }, catalog)).toBeNull();
    expect(sectionPayload("scenario", null, catalog)).toBeNull();
  });

  it("a section that authors only its parties has no field group: it is not shown as authoring nothing", () => {
    // The world of the captured draft: vendors and a Pop, and no other key.
    const authored = document_.world as Record<string, unknown>;
    expect(Object.keys(authored)).toEqual(["vendor_agents", "pops"]);
    expect((authored.vendor_agents as unknown[]).length).toBeGreaterThan(0);
    expect(sectionPayload("world", document_, catalog)).toBeNull();
    // A section that is an empty mapping authors nothing, and is shown so.
    const empty = sectionPayload("simulation", { simulation: {} }, catalog)!;
    expect(empty.sections[0].fields).toEqual([]);
    // A world with no party yet is shown as it is authored.
    const blank = sectionPayload("world", { world: { vendor_agents: [], pops: [] } }, catalog)!;
    expect(blank.sections[0].fields.map((f) => [f.key, f.value])).toEqual([
      ["vendor_agents", []],
      ["pops", []],
    ]);
  });

  it("the note of a section with no fields says what is true of it", () => {
    const session = captured.openValid().body;
    expect(sectionNote("world", session, document_, 0)).toBe(
      "The vendors, products and Pops of the world are the parties in the list.",
    );
    // Entries to choose from, or none.
    expect(sectionNote("calendars", session, document_, 2)).toMatch(/choose one under the section/);
    const none = sectionNote("calendars", session, document_, 0);
    expect(none).toBe("This world has no entry under Calendars.");
    expect(none).not.toMatch(/choose one/);
    expect(sectionNote("regions", null, null, 0)).toBe("This world has no entry under Regions.");
    expect(sectionNote("fx", session, document_, 0)).toBe("The draft has no fx section.");
    expect(sectionNote("fx", null, null, 0)).toMatch(/once the text is open as a draft/);
  });

  it("names a section as a node of its own, and reads the section a path starts in", () => {
    expect(sectionNodeId("fx")).toBe("section:fx");
    expect(sectionOfPath("simulation.agent_method_order")).toBe("simulation");
    expect(sectionOfPath("world.pops[].product_links")).toBe("world");
    expect(sectionOfPath("pipeline")).toBe("pipeline");
    expect(sectionOfPath("config_version")).toBeNull();
    expect(sectionOfPath(null)).toBeNull();
  });

  it("the entity pane shows them as it shows an answer of the service, and asks the service for nothing", async () => {
    const { calls } = installFetch(() => undefined);
    const user = userEvent.setup();
    const session: SessionState = captured.openValid().body;
    const onPreview = vi.fn();
    const payload = sectionPayload("control_defaults", document_, catalog)!;
    const panel = (mode: "inspect" | "edit") => (
      <EntityPanel
        session={session}
        mode={mode}
        nodeId={null}
        local={payload}
        onPreview={onPreview}
        onOpenOperation={vi.fn()}
        catalog={catalog}
      />
    );
    const view = render(panel("inspect"));
    expect(screen.getByTestId("entity-panel")).toHaveAttribute("data-state", "ready");
    expect(screen.getByTestId("entity-panel")).toHaveAttribute("data-node-id", "section:control_defaults");
    expect(screen.getByTestId("entity-kind")).toHaveTextContent("config section");
    expect(screen.getByTestId("entity-title")).toHaveTextContent("Control Defaults");
    expect(screen.getAllByTestId("entity-field").map((f) => f.getAttribute("data-key"))).toEqual(
      Object.keys(document_.control_defaults as object),
    );
    expect(screen.getByTestId("entity-panel").querySelectorAll("input, select, textarea")).toHaveLength(0);
    expect(screen.getByTestId("entity-raw")).not.toHaveAttribute("open");
    expect(screen.getByTestId("entity-raw")).toHaveTextContent("Raw section of the draft");

    view.rerender(panel("edit"));
    await user.click(screen.getByTestId("entity-input-accepting_onboard"));
    await user.click(screen.getByTestId("entity-preview"));
    expect(onPreview).toHaveBeenCalledWith([
      { op: "set_control_defaults", args: { accepting_onboard: false } },
    ]);
    expect(calls).toEqual([]);
  });
});

describe("partiesOf: the list of World", () => {
  it("groups the products under the vendor that owns them, by the owns edges of the analysis", () => {
    const analysis: AnalysisReport = captured.openValid().body.analysis;
    const parties = partiesOf(analysis);
    expect(parties.vendors.map((g) => [g.vendor.id, g.products.map((p) => p.id)])).toEqual([
      ["vendor:vendor_alpha", ["product:vendor_alpha/prod_prepaid_alpha"]],
      ["vendor:vendor_merchants_row", ["product:vendor_merchants_row/prod_card_acceptance"]],
    ]);
    expect(parties.loose).toEqual([]);
    expect(parties.pops.map((p) => p.id)).toEqual(["pop:pop_main"]);
  });

  it("a product no vendor owns is still listed, and no analysis gives an empty list", () => {
    const analysis: AnalysisReport = captured.openValid().body.analysis;
    const orphaned: AnalysisReport = {
      ...analysis,
      graph: { ...analysis.graph, edges: analysis.graph.edges.filter((e) => e.kind !== "owns") },
    };
    const parties = partiesOf(orphaned);
    expect(parties.vendors.every((g) => g.products.length === 0)).toBe(true);
    expect(parties.loose.map((p) => p.id).sort()).toEqual(
      ["product:vendor_alpha/prod_prepaid_alpha", "product:vendor_merchants_row/prod_card_acceptance"].sort(),
    );
    expect(partiesOf(null)).toEqual({ vendors: [], loose: [], pops: [] });
  });
});

describe("ViewTabs and the layout rule", () => {
  it("one tab per view, in the order of chapter 104, the open one selected, each tied to its panel", async () => {
    const user = userEvent.setup();
    const onOpen = vi.fn();
    render(<ViewTabs open="kits" onOpen={onOpen} counts={{ checks: { count: 4, tone: "error" } }} />);
    const tabs = screen.getAllByRole("tab");
    expect(VIEWS.map((v) => v.label)).toEqual(["World", "Graph", "Kits", "Checks", "Assistant", "Draft"]);
    expect(tabs.map((t) => t.getAttribute("data-testid"))).toEqual(VIEWS.map((v) => `view-tab-${v.name}`));
    expect(tabs.map((t) => t.getAttribute("aria-selected"))).toEqual([
      "false",
      "false",
      "true",
      "false",
      "false",
      "false",
    ]);
    for (const tab of tabs) expect(tab.getAttribute("aria-controls")).toMatch(/^wb-view-panel-/);
    expect(screen.getByTestId("view-tab-count-checks")).toHaveTextContent("4");
    expect(screen.queryByTestId("view-tab-count-world")).toBeNull();
    await user.click(screen.getByTestId("view-tab-draft"));
    expect(onOpen).toHaveBeenCalledWith("draft");
  });

  it("a count of zero is not shown", () => {
    render(<ViewTabs open="world" onOpen={vi.fn()} counts={{ checks: { count: 0 } }} />);
    expect(screen.queryByTestId("view-tab-count-checks")).toBeNull();
  });

  it("a view stacks below 1100 pixels of width, and not at 1100", () => {
    expect(layoutForWidth(1099)).toBe("stacked");
    expect(layoutForWidth(1100)).toBe("side");
    expect(layoutForWidth(1024)).toBe("stacked");
    expect(layoutForWidth(1280)).toBe("side");
  });

  it("the hook reads the width of its element where there is one, else the window's", () => {
    function Probe() {
      const { layout, ref } = useViewLayout();
      return <div data-testid="probe" data-layout={layout} ref={ref} />;
    }
    setPageWidth(1400);
    // The element is measured narrower than the window.
    const measured = vi
      .spyOn(Element.prototype, "getBoundingClientRect")
      .mockReturnValue({ width: 900 } as DOMRect);
    const view = render(<Probe />);
    expect(screen.getByTestId("probe")).toHaveAttribute("data-layout", "stacked");
    view.unmount();
    // No layout box (a test document): the window's width stands in.
    measured.mockReturnValue({ width: 0 } as DOMRect);
    render(<Probe />);
    expect(screen.getByTestId("probe")).toHaveAttribute("data-layout", "side");
    act(() => setPageWidth(800));
    expect(screen.getByTestId("probe")).toHaveAttribute("data-layout", "stacked");
  });
});
