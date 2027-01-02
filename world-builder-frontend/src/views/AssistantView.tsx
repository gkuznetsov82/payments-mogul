// Assistant: the design assistant of spec 97, on the width of the view
// (chapter 104 §Assistant).
//
// The view is the frame. The panel itself (components/AssistantPanel.tsx)
// stays in the page's tree for as long as a draft is open, so its
// conversation outlasts a look at another view, and draws itself into the
// element this view hands to `onSlot`. While the view is closed there is no
// such element and the panel draws nothing.

import type { SessionState } from "../lib/editorTypes";
import { viewPanelId, viewTabId } from "./ViewTabs";

export interface AssistantViewProps {
  session: SessionState | null;
  /** The element the assistant panel is drawn into, or null when it is gone. */
  onSlot: (element: HTMLElement | null) => void;
}

export function AssistantView({ session, onSlot }: AssistantViewProps) {
  return (
    <section
      role="tabpanel"
      id={viewPanelId("assistant")}
      aria-labelledby={viewTabId("assistant")}
      className="wb-view wb-view-assistant"
      data-testid="view-assistant"
    >
      {session ? (
        <div className="wb-slot wb-assistant-slot" data-testid="slot-assistant" ref={onSlot}>
          <h2>Assistant</h2>
        </div>
      ) : (
        <div className="wb-view-empty" data-testid="assistant-no-draft">
          <h2>No draft is open</h2>
          <p>
            The assistant proposes operations on an open draft, and each proposal waits for your
            confirm. Open a world first.
          </p>
        </div>
      )}
    </section>
  );
}
