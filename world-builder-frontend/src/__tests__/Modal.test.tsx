/* The modal surface of the editor dialogs (components/Modal.tsx): it says
 * `aria-modal`, so it takes the keyboard focus when it opens, keeps Tab
 * inside, and gives the focus back to what opened it.
 */

import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { Modal, tabStops } from "../components/Modal";

/** A page with a button that opens a dialog, and controls behind it. */
function Page({ nested = false }: { nested?: boolean }) {
  const [first, setFirst] = useState(false);
  const [second, setSecond] = useState(false);
  return (
    <div>
      <button type="button" data-testid="before">
        before
      </button>
      <button type="button" data-testid="opener" onClick={() => setFirst(true)}>
        open
      </button>
      <button type="button" data-testid="after">
        after
      </button>
      {first && (
        <Modal title="First" testId="first" onDismiss={() => setFirst(false)}>
          <input data-testid="first-input" aria-label="name" />
          <details>
            <summary>more</summary>
            <button type="button" data-testid="folded">
              folded
            </button>
          </details>
          <button type="button" data-testid="first-next" onClick={() => setSecond(true)}>
            next
          </button>
          <button type="button" data-testid="first-swap" onClick={() => { setSecond(true); setFirst(false); }}>
            swap
          </button>
          <button type="button" data-testid="first-close" onClick={() => setFirst(false)}>
            close
          </button>
        </Modal>
      )}
      {second && (
        <Modal title="Second" testId="second" onDismiss={() => setSecond(false)}>
          {nested && (
            <button type="button" data-testid="second-drop-first" onClick={() => setFirst(false)}>
              drop first
            </button>
          )}
          <button type="button" data-testid="second-close" onClick={() => setSecond(false)}>
            close
          </button>
        </Modal>
      )}
    </div>
  );
}

describe("Modal: keyboard focus", () => {
  it("takes the focus when it opens, so the next Tab is its first control", async () => {
    const user = userEvent.setup();
    render(<Page />);
    screen.getByTestId("opener").focus();
    await user.keyboard("{Enter}");
    const dialog = screen.getByTestId("first");
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog).toHaveAttribute("tabindex", "-1");
    expect(dialog).toHaveFocus();
    await user.tab();
    expect(screen.getByRole("button", { name: "Close dialog" })).toHaveFocus();
    await user.tab();
    expect(screen.getByTestId("first-input")).toHaveFocus();
  });

  it("keeps Tab and Shift+Tab inside the dialog and wraps at its ends", async () => {
    const user = userEvent.setup();
    render(<Page />);
    await user.click(screen.getByTestId("opener"));
    const dialog = screen.getByTestId("first");
    const stops = tabStops(dialog);
    // The control inside the folded <details> is not a stop; its summary is.
    expect(stops.map((el) => el.getAttribute("data-testid") ?? el.tagName)).toEqual([
      "BUTTON",
      "first-input",
      "SUMMARY",
      "first-next",
      "first-swap",
      "first-close",
    ]);
    // From the last control Tab goes to the first, not to the page behind.
    screen.getByTestId("first-close").focus();
    await user.tab();
    expect(stops[0]).toHaveFocus();
    // From the first control Shift+Tab goes to the last.
    await user.tab({ shift: true });
    expect(screen.getByTestId("first-close")).toHaveFocus();
    // Every stop of a full round is inside the dialog.
    for (let i = 0; i < stops.length + 2; i += 1) {
      await user.tab();
      expect(dialog.contains(document.activeElement)).toBe(true);
    }
    // Shift+Tab from the dialog itself (nothing chosen yet) goes to the last.
    dialog.focus();
    await user.tab({ shift: true });
    expect(screen.getByTestId("first-close")).toHaveFocus();
    // A focus that got out is brought back by the next Tab.
    screen.getByTestId("after").focus();
    await user.tab();
    expect(stops[0]).toHaveFocus();
  });

  it("gives the focus back to the control that opened it", async () => {
    const user = userEvent.setup();
    render(<Page />);
    await user.click(screen.getByTestId("opener"));
    await user.click(screen.getByTestId("first-close"));
    expect(screen.queryByTestId("first")).toBeNull();
    expect(screen.getByTestId("opener")).toHaveFocus();
    // Escape closes it the same way.
    await user.keyboard("{Enter}");
    expect(screen.getByTestId("first")).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(screen.getByTestId("opener")).toHaveFocus();
  });

  it("a dialog that replaces another takes the focus and returns it to the first opener", async () => {
    const user = userEvent.setup();
    render(<Page />);
    await user.click(screen.getByTestId("opener"));
    // One closes as the other opens (the form closes into the preview).
    await user.click(screen.getByTestId("first-swap"));
    expect(screen.queryByTestId("first")).toBeNull();
    expect(screen.getByTestId("second")).toHaveFocus();
    await user.click(screen.getByTestId("second-close"));
    expect(screen.getByTestId("opener")).toHaveFocus();
  });

  it("only the dialog opened last holds the focus; closing the one under it does not take it away", async () => {
    const user = userEvent.setup();
    render(<Page nested />);
    await user.click(screen.getByTestId("opener"));
    await user.click(screen.getByTestId("first-next"));
    const second = screen.getByTestId("second");
    expect(second).toHaveFocus();
    // Tab stays in the second dialog while the first is still open under it.
    for (let i = 0; i < 5; i += 1) {
      await user.tab();
      expect(second.contains(document.activeElement)).toBe(true);
    }
    // The first dialog goes away under the second: the focus stays put.
    await user.click(screen.getByTestId("second-drop-first"));
    expect(screen.queryByTestId("first")).toBeNull();
    expect(second.contains(document.activeElement)).toBe(true);
    // The second was opened from inside the first, which is gone: the focus
    // returns to the control on the page that opened the first.
    await user.click(screen.getByTestId("second-close"));
    expect(screen.getByTestId("opener")).toHaveFocus();
  });

  it("Escape dismisses the dialog opened last and no dialog under it", async () => {
    const user = userEvent.setup();
    render(<Page nested />);
    await user.click(screen.getByTestId("opener"));
    await user.type(screen.getByTestId("first-input"), "typed by the author");
    await user.click(screen.getByTestId("first-next"));
    expect(screen.getByTestId("second")).toHaveFocus();
    // One Escape: the top dialog goes, the one under it stays with its input.
    await user.keyboard("{Escape}");
    expect(screen.queryByTestId("second")).toBeNull();
    expect(screen.getByTestId("first")).toBeInTheDocument();
    expect(screen.getByTestId("first-input")).toHaveValue("typed by the author");
    // The next Escape is the first dialog's.
    await user.keyboard("{Escape}");
    expect(screen.queryByTestId("first")).toBeNull();
    expect(screen.getByTestId("opener")).toHaveFocus();
  });

  it("a dialog that closes over one still open gives the focus back into that dialog", async () => {
    const user = userEvent.setup();
    render(<Page nested />);
    await user.click(screen.getByTestId("opener"));
    await user.click(screen.getByTestId("first-next"));
    await user.click(screen.getByTestId("second-close"));
    // Back on the control of the first dialog that had the focus, not on the
    // page behind it: Enter there acts in the dialog.
    const first = screen.getByTestId("first");
    expect(screen.getByTestId("first-next")).toHaveFocus();
    expect(first.contains(document.activeElement)).toBe(true);
    // Tab stays in the first dialog again.
    for (let i = 0; i < 6; i += 1) {
      await user.tab();
      expect(first.contains(document.activeElement)).toBe(true);
    }
    // The same when the top dialog is dismissed with Escape.
    await user.click(screen.getByTestId("first-next"));
    expect(screen.getByTestId("second")).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(screen.getByTestId("first-next")).toHaveFocus();
    // Closed at last, the focus returns to the page control that opened it.
    await user.click(screen.getByTestId("first-close"));
    expect(screen.getByTestId("opener")).toHaveFocus();
  });

  it("a dialog that opens over another without a click in it (an answer that arrives) is the top one too", async () => {
    const user = userEvent.setup();
    function Arriving() {
      const [first, setFirst] = useState(true);
      const [second, setSecond] = useState(false);
      return (
        <div>
          <button type="button" data-testid="arrive" onClick={() => setSecond(true)}>
            arrive
          </button>
          {first && (
            <Modal title="First" testId="first" onDismiss={() => setFirst(false)}>
              <input data-testid="first-input" aria-label="name" />
            </Modal>
          )}
          {second && (
            <Modal title="Second" testId="second" onDismiss={() => setSecond(false)}>
              <button type="button">ok</button>
            </Modal>
          )}
        </div>
      );
    }
    render(<Arriving />);
    const input = screen.getByTestId("first-input");
    await user.type(input, "kept");
    // The second dialog opens with the focus still in the first one's input.
    act(() => screen.getByTestId("arrive").click());
    expect(screen.getByTestId("second")).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(screen.queryByTestId("second")).toBeNull();
    expect(screen.getByTestId("first")).toBeInTheDocument();
    expect(input).toHaveValue("kept");
    expect(input).toHaveFocus();
  });
});
