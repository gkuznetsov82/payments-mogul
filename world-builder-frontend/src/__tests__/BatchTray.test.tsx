/* The batch tray (components/BatchTray.tsx): the operations queued to be
 * previewed as one batch, in order.
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { BatchTray } from "../components/BatchTray";
import type { OperationCall } from "../lib/editorTypes";

const QUEUE: OperationCall[] = [
  { op: "clone_pop", args: { pop_id: "pop_main", new_pop_id: "pop_two" } },
  { op: "set_deposit_opening", args: { product_id: "bank_p", holder_id: "pop_two", opening_amount: 10 } },
];

function setup(operations: OperationCall[], busy = false) {
  const handlers = { onRemove: vi.fn(), onClear: vi.fn(), onPreview: vi.fn() };
  render(<BatchTray operations={operations} busy={busy} {...handlers} />);
  return { ...handlers, user: userEvent.setup() };
}

describe("BatchTray", () => {
  it("renders nothing while no operation is queued", () => {
    setup([]);
    expect(screen.queryByTestId("batch-tray")).toBeNull();
  });

  it("lists the queued operations in batch order and counts them on the preview button", () => {
    setup(QUEUE);
    expect(screen.getByTestId("batch-tray")).toHaveAttribute("data-count", "2");
    const items = screen.getAllByTestId("batch-item");
    expect(items.map((i) => i.getAttribute("data-op"))).toEqual(["clone_pop", "set_deposit_opening"]);
    expect(items[0]).toHaveTextContent("1. clone_pop");
    expect(items[1]).toHaveTextContent("2. set_deposit_opening");
    // The arguments are at hand without opening anything.
    expect(items[0].getAttribute("title")).toContain("pop_two");
    expect(screen.getByTestId("batch-preview")).toHaveTextContent("Preview batch (2)");
  });

  it("reports remove by position, clear and preview", async () => {
    const { onRemove, onClear, onPreview, user } = setup(QUEUE);
    await user.click(within(screen.getAllByTestId("batch-item")[1]).getByTestId("batch-item-remove"));
    expect(onRemove).toHaveBeenCalledWith(1);
    await user.click(screen.getByTestId("batch-clear"));
    expect(onClear).toHaveBeenCalledTimes(1);
    await user.click(screen.getByTestId("batch-preview"));
    expect(onPreview).toHaveBeenCalledTimes(1);
  });

  it("offers to open a queued operation again, by position, when the page can edit it", async () => {
    const onEdit = vi.fn();
    const handlers = { onRemove: vi.fn(), onClear: vi.fn(), onPreview: vi.fn() };
    render(<BatchTray operations={QUEUE} onEdit={onEdit} {...handlers} />);
    const user = userEvent.setup();
    const items = screen.getAllByTestId("batch-item");
    const edit = within(items[1]).getByTestId("batch-item-edit");
    expect(edit).toHaveAccessibleName("Edit set_deposit_opening, operation 2 of the batch");
    await user.click(edit);
    expect(onEdit).toHaveBeenCalledWith(1);
    expect(handlers.onRemove).not.toHaveBeenCalled();
    expect(handlers.onPreview).not.toHaveBeenCalled();
  });

  it("has no edit action without a handler for it", () => {
    setup(QUEUE);
    expect(screen.queryByTestId("batch-item-edit")).toBeNull();
  });

  it("does not preview while a request runs", () => {
    setup(QUEUE, true);
    expect(screen.getByTestId("batch-preview")).toBeDisabled();
  });

  it("stays the batch that was sent while a request runs: no edit, no remove, no clear", async () => {
    // The answer to a preview of the batch names places of the batch as it
    // was sent; the tray cannot change under it.
    const onEdit = vi.fn();
    const handlers = { onRemove: vi.fn(), onClear: vi.fn(), onPreview: vi.fn() };
    const view = render(<BatchTray operations={QUEUE} busy onEdit={onEdit} {...handlers} />);
    const user = userEvent.setup();
    const controls = () => [
      ...screen.getAllByTestId("batch-item-edit"),
      ...screen.getAllByTestId("batch-item-remove"),
      screen.getByTestId("batch-clear"),
    ];
    expect(controls()).toHaveLength(2 * QUEUE.length + 1);
    for (const control of controls()) {
      expect(control).toBeDisabled();
      await user.click(control);
    }
    expect(onEdit).not.toHaveBeenCalled();
    expect(handlers.onRemove).not.toHaveBeenCalled();
    expect(handlers.onClear).not.toHaveBeenCalled();
    // Once the answer is there they act again.
    view.rerender(<BatchTray operations={QUEUE} onEdit={onEdit} {...handlers} />);
    for (const control of controls()) expect(control).toBeEnabled();
    await user.click(screen.getAllByTestId("batch-item-remove")[0]);
    expect(handlers.onRemove).toHaveBeenCalledWith(0);
  });
});
