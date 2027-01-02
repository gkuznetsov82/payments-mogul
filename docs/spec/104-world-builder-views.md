# World Builder views

**Status:** Ready 2027-01-02. Binding with accepted ADR-0012 decisions 39–40. The owner approved this layout on 2027-01-02.
**Binding level:** Product and UI contract for the World Builder page. Editing behavior stays in `97`. Viewer behavior stays in `74`, except where this chapter replaces the page layout.

## Purpose

The World Builder page puts the graph, the party fields, the kits, the checks, the assistant, and the draft on one three-column screen. On a smaller screen that page is unreadable. The graph is a visualization. It is not the home of the editor now that the author has forms, kits, and an assistant.

This chapter splits the page into views. Each view is readable on its own. The graph keeps pan, zoom, selection, and a minimap that shows the part of the graph outside the current view.

**Cross-references:** viewer **`74`**; editor **`97`**; ADR-0012; handoff **`105`**.

---

## Problem

The delivered page uses a fixed grid of `280px`, the remaining width, and `360px`. Two toolbars wrap above it. Fit view shrinks the whole topology into the graph column. The side columns hold the section list, kits, YAML, fields, diagnostics, and the assistant. A smaller screen, including the screen used while traveling, cannot show those jobs.

The minimap is the small square on the graph. It draws the rectangle of the current view. On the page the owner reviewed, the rest of that square is empty. A minimap that omits the nodes cannot show how much of the graph lies outside the view.

---

## Views

The page has six views. One view is open at a time. The open view uses the width under the chrome.

| View | What it holds |
|---|---|
| **World** | The home view. A list of parties and config sections, and the labeled fields of the selection. |
| **Graph** | The topology graph or the pipeline graph, and nothing else from the other views. |
| **Kits** | The kit catalogue and the form of the chosen kit. |
| **Checks** | The diagnostics list. |
| **Assistant** | The design assistant. |
| **Draft** | The draft YAML, open and paste, validate, normalize, analyze, and the normalized preview. |

World opens when a draft is opened. The open view, the selection, and the graph viewport stay while the author switches views. Closing the draft returns the page to World.

Inspect and Edit use the same six views. In Inspect, fields and kit descriptions are read-only. In Edit, the same places are forms.

### Chrome

One bar sits above the views. It shows the draft name, the validity badge, and whether the draft is saved. It keeps **Undo**, **Save draft**, and **Export** visible.

A menu on that bar holds **New world**, **Open** a template, **Open YAML**, **Reopen draft**, **Close**, **Redo**, and the Inspect / Edit switch.

A draft with hard errors keeps its banner on every view. The world can be edited, saved, and visualized. It cannot be exported.

The second toolbar of the delivered page is retired. Topology, Pipeline, Fit, layout, spacing, edge filters, focus, and node search belong to Graph. Validate, Normalize, and Analyze belong to Draft.

### World

World lists vendors, their products, and Pops. It also lists the config sections chapter `74` names, so a section can be opened without the graph.

Selecting a party or a section shows its labeled fields beside the list. The raw analysis payload stays a collapsed secondary view. In Edit, saving the fields previews the operation, as `97` already requires.

**Show on graph** opens Graph with that party selected and the viewport on its neighborhood.

When the view is narrower than 1100 CSS pixels, the list sits above the fields. Selecting a party still shows its fields. The author can return to the list.

### Graph

Graph uses the full width of the view. It keeps the canvas contract of `74`: pan, zoom, selection, drag, fit, auto layout, reset, topology and pipeline modes, pipeline scope, progressive disclosure, and focus.

The graph opens at a readable zoom on the current neighborhood. Fit is an action the author takes. Opening Graph does not shrink the whole world into the canvas.

**Find a node** moves the viewport to the match. Fading the other nodes, with the match left off screen, does not meet this rule.

In Edit, the graph actions of `97` stay on Graph: add vendor, add product, add Pop, connect a product link, connect a channel link, and bind a role.

Selecting a node or an edge shows its id, kind, and label on Graph. **Open fields** opens that selection in World.

#### Minimap

Graph shows a minimap. The minimap draws one mark for every node of the graph currently shown, including nodes outside the viewport. Each mark uses the kind color chapter `74` already gives that node. The minimap draws a rectangle for the part of the graph inside the viewport.

A mark outside the rectangle stays visible. The empty area of the minimap is the part of the graph the author is not looking at.

When the whole graph is inside the viewport, the rectangle covers the minimap and the marks stay visible inside it.

Clicking or dragging on the minimap moves the viewport. The minimap uses the dark theme of `74`.

A minimap that draws the viewport rectangle and omits the node marks does not meet this chapter.

### Kits

Kits lists each kit and the party shape it creates. Choosing a kit opens its form in the same view. Preview and confirm stay the preview of `97`.

When the view is narrower than 1100 CSS pixels, the catalogue sits above the form.

### Checks

Checks lists every diagnostic with its code, message, and location. The list updates after every preview and every confirm.

**Open party** opens the party the diagnostic names in World, and in Edit opens the field when the location is known. **Show on graph** opens Graph and centers the graph target when one exists. A diagnostic with no graph target says so, as `74` requires.

### Assistant

Assistant is the panel of `97`. The key, the connection, the request, and the proposal preview use the width of the view. A proposal still waits for the author's confirm.

### Draft

Draft shows the YAML of the open draft. While a session is open, that text changes through operations. With no session, the author can paste YAML or open a file. Validate, Normalize, Analyze, and the normalized preview are on this view.

---

## What this chapter replaces

- The fixed three-column page of the delivered World Builder.
- The rule in `74` and `97` that selecting a node opens a details pane beside the graph. The fields open in World. Graph keeps the selection label and **Open fields**.
- The rule in `74` that a diagnostic click only focuses the graph. The author can open the party in World or show the target on Graph.
- A minimap whose only visible content is the viewport rectangle.

The graph, the diagnostics, the structured fields, the kits, the assistant, and the draft all remain. They no longer share one screen.

---

## Acceptance criteria

1. With `configs/prototype_v3_runtime_example.yaml` open, the page shows the six views World, Graph, Kits, Checks, Assistant, and Draft. World is the view that opens. The graph is absent from World, Kits, Checks, Assistant, and Draft.
2. At a viewport of 1280 by 800 CSS pixels, World shows the party list and the selected party's labeled fields together, and the field labels and values can be read. At 1024 by 768, World stacks the list and the fields, and the selected party's fields can be read. Neither size uses a three-column page.
3. Graph fills the view. Opening it on the default world leaves the labels of the nodes in the current neighborhood readable at 1280 by 800. Fit remains available and is not the opening camera.
4. On Graph, the minimap shows a mark for a node that is outside the viewport and a rectangle for the viewport. Clicking the minimap moves the viewport. When Fit has brought the whole graph into the viewport, the marks remain visible inside the rectangle.
5. Find a node on Graph moves the viewport so the matching node is inside the view.
6. Selecting Alpha Prepaid Card on Graph and choosing Open fields shows that product's labeled fields in World. Show on graph from those fields returns to Graph with that product selected.
7. A diagnostic on Checks offers Open party and, when a graph target exists, Show on graph. Open party shows the named party in World.
8. Kits, Assistant, and Draft each use the width of the view. A kit can be chosen and previewed from Kits. The assistant connection fields are on Assistant. The draft YAML and Validate are on Draft.
9. Undo, Save draft, Export, the validity badge, and the hard-error banner remain reachable from every view.
10. `v0_viewer` load, validate, visualize, and export of an unchanged document still work. No simulation outcome changes.

---

## Deferred

- A second graph beside the fields.
- Remembering the open view across drafts.
- A phone layout below 768 CSS pixels, beyond the stacking rule above.
