// The Assistant panel (spec 97 §Design assistant; ADR-0012 decisions 11, 12).
//
// EXTENSION POINT. App.tsx renders this in the right pane whenever a session
// is open. The next delivery stage fills it with the connection form
// (provider kind `openai_compatible`, base URL, API key, model), the
// conversation, and Disconnect, over the routes of
// engine/world_builder/assistant.py (client: `editorApi.assistantStatus`,
// `assistantConnect`, `assistantMessage`, `assistantDisconnect`).
//
// The key is sent to the local World Builder process and lives there for the
// session. The page must not keep it: no localStorage, no sessionStorage, and
// the input is cleared once the service has answered.
//
// PROPS
//   sessionId   the open session id
//   assistant   `session.assistant`: `{connected, ...}`; never the key
//   onProposal  (previewBody) => void. A batch the assistant proposed, already
//               previewed by the service. App.tsx shows it in the preview
//               dialog; the user confirms there. The assistant never applies.
//   onChanged   () => void. Call after connect, disconnect or a message, so
//               App.tsx reads the session again (assistant status, pending
//               previews).
//
// Until then this shows the connection status only.

import type { AssistantStatus, PreviewBody } from "../lib/editorTypes";

export interface AssistantPanelProps {
  sessionId: string;
  assistant: AssistantStatus;
  onProposal: (preview: PreviewBody) => void;
  onChanged: () => void;
}

export function AssistantPanel({ sessionId, assistant }: AssistantPanelProps) {
  const connected = Boolean(assistant?.connected);
  return (
    <section
      className="wb-assistant"
      data-testid="assistant-panel"
      data-session-id={sessionId}
      data-connected={connected ? "true" : "false"}
    >
      <p className="wb-muted" data-testid="assistant-status">
        {connected
          ? `Connected${assistant.model ? ` to ${assistant.model}` : ""}.`
          : "Not connected."}
      </p>
    </section>
  );
}
