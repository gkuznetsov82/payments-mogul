// The Assistant panel (spec 97 §Editor UI and §Design assistant "In-app
// assistant with bring-your-own key"; ADR-0012 decisions 11, 12).
//
// App.tsx holds this for as long as a session is open, and it is drawn in the
// Assistant view (chapter 104 §Assistant; see `mount` below). It talks
// to the routes of engine/world_builder/assistant.py through `editorApi`
// (`assistantStatus`, `assistantConnect`, `assistantMessage`,
// `assistantDisconnect`, and `getPreview` for a proposal).
//
// NOT CONNECTED: a form asks for the provider kind (the kinds the service
// says it supports), the base URL, the API key and the model name.
// CONNECTED: the status line, Disconnect, the conversation of this page
// session, the proposals of each answer, and the message box.
//
// THE KEY. The service is the only holder of the key (ADR-0012 decision 11).
// The page keeps it nowhere:
//   - The key input is UNCONTROLLED. Its text is the live value of one DOM
//     input and nothing else: not React state (React mirrors a controlled
//     input's value into the `value` attribute, which would put the key in
//     the serialized DOM), not a ref to the string, not a prop.
//   - Connect reads the input once, empties it before the request leaves,
//     and sends the key in the body of `POST .../assistant/connect` only.
//   - Nothing here writes localStorage, sessionStorage, a cookie, IndexedDB,
//     the URL or the console. The base URL and the model are shown from the
//     service's status and kept in component state only.
//   - No response carries the key, so nothing this panel renders can show it.
//   - The service masks the key where the model endpoint repeats it, unless
//     the key is shorter than 8 characters: it treats that as a placeholder
//     for an endpoint that needs no key. Its status says which case holds
//     (`key_scrubbed`), and while it is false the panel says so in one line.
//     An answer without the field is read as true.
//
// THE ASSISTANT NEVER APPLIES. An answer may carry previews the service
// already made (origin `assistant`). The panel hands a preview body to
// `onProposal`; App.tsx shows it in the ordinary preview dialog and the user
// confirms there. When the author has a dialog open as the answer arrives,
// the page leaves it alone: the proposal stays pending in the session, and
// Review (here, or in the page's list of waiting batches) opens it later.
// This file has no call to `apply`.
//
// PROPS
//   sessionId   the open session id. A change resets the whole panel.
//   assistant   `session.assistant`: `{connected, ...}`; never the key. When
//               it disagrees with what the panel last read (the process
//               dropped the key, or another page connected), the panel reads
//               the status again.
//   onProposal  (previewBody) => void. Opens the preview dialog, unless the
//               author has a dialog open.
//   onChanged   () => void. Called after connect, disconnect and every
//               message exchange, so App.tsx reads the session again
//               (assistant status, pending previews).
//   mount       optional. Where the panel is drawn. The page has six views
//               and only the open one is in the document (chapter 104), yet
//               the conversation of a draft must outlast a look at another
//               view. So App.tsx keeps the panel in its tree for as long as
//               the draft is open and passes the element of the Assistant
//               view here: the panel draws itself into that element, and
//               draws nothing while the view is closed (`null`). Its state,
//               a request in flight included, stays. Left out (`undefined`),
//               the panel is drawn where it stands.
//               The key input is not kept: it is one DOM input and is gone
//               with the view, so a key typed and not sent is typed again.

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
  type SyntheticEvent,
} from "react";
import { createPortal } from "react-dom";

import { ApiRefusal, editorApi } from "../lib/editorApi";
import { previewFindingCounts, type PreviewFindingCounts } from "../lib/editorFormat";
import type {
  AssistantConnectRequest,
  AssistantProposal,
  AssistantStatus,
  PreviewBody,
} from "../lib/editorTypes";
import "./assistantPanel.css";

export interface AssistantPanelProps {
  sessionId: string;
  assistant: AssistantStatus;
  onProposal: (preview: PreviewBody) => void;
  onChanged: () => void;
  mount?: HTMLElement | null;
}

/** A refusal or a failed request, as the panel shows it. */
interface PanelError {
  /** `reason` of the structured refusal; null when the service did not answer one. */
  reason: string | null;
  message: string;
  /** HTTP status of the answer; null when the request did not complete. */
  status: number | null;
  /** 502 assistant_upstream_error: the status the model endpoint answered. */
  upstreamStatus: number | null;
  /** 502 assistant_upstream_error: the endpoint's text, scrubbed by the service. */
  upstreamDetail: string | null;
}

interface UserEntry {
  id: number;
  role: "user";
  text: string;
  /** The service refused the message, so it is not part of the conversation it holds. */
  failed: boolean;
}

interface AssistantEntry {
  id: number;
  role: "assistant";
  text: string;
  proposals: AssistantProposal[];
  /** The preview this answer opened in the preview dialog. */
  openedPreviewId: string | null;
  /** How many route mismatches and companion fixes that preview carries
   *  (spec 97 §Companion fixes, Mismatch report); the dialog shows them. */
  openedFindings: PreviewFindingCounts | null;
  /** Batches the model proposed that the editor refused, so no preview exists. */
  refusedBatches: number;
  stopped: string;
}

type Entry = UserEntry | AssistantEntry;

/** What Review last learned about one proposal. */
interface ProposalNote {
  state: "opening" | "applied" | "gone" | "error";
  message: string | null;
}

/** The tool of engine/world_builder/assistant.py that makes a preview. */
const PREVIEW_TOOL = "preview_operations";

const REDACTED = "[redacted]";

/** The shortest key that is masked in displayed text. The same rule as the
 *  service's `MIN_SCRUB_KEY_LENGTH` (engine/world_builder/assistant_adapter.py):
 *  a shorter key is a placeholder for an endpoint that needs none, and masking
 *  it would cut ordinary words and numbers out of a message. */
const MIN_MASKED_KEY_LENGTH = 8;

function toPanelError(exc: unknown): PanelError {
  if (exc instanceof ApiRefusal) {
    const body = exc.body ?? {};
    return {
      reason: exc.reason,
      message: exc.message,
      status: exc.status,
      upstreamStatus: typeof body.upstream_status === "number" ? body.upstream_status : null,
      upstreamDetail:
        typeof body.upstream_detail === "string" && body.upstream_detail
          ? body.upstream_detail
          : null,
    };
  }
  return {
    reason: null,
    message: exc instanceof Error && exc.message ? exc.message : "the request failed",
    status: null,
    upstreamStatus: null,
    upstreamDetail: null,
  };
}

/** `error` with every occurrence of `secret` replaced, when the key is long
 *  enough to be one (`MIN_MASKED_KEY_LENGTH`). The service never repeats a
 *  submitted value; this covers an answer that is not the service's. */
function withoutSecret(error: PanelError, secret: string): PanelError {
  if (secret.length < MIN_MASKED_KEY_LENGTH) return error;
  const clean = (text: string) => text.split(secret).join(REDACTED);
  return {
    ...error,
    message: clean(error.message),
    upstreamDetail: error.upstreamDetail === null ? null : clean(error.upstreamDetail),
  };
}

function errorLead(error: PanelError): string {
  switch (error.reason) {
    case "assistant_upstream_error":
      return "The model endpoint failed";
    case "assistant_busy":
      return "The assistant is busy";
    case "assistant_not_connected":
      return "The assistant is not connected";
    case "unsupported_provider_kind":
      return "Provider kind not supported";
    case "invalid_request":
      return "The request was refused";
    case "session_not_found":
      return "The session is not open";
    default:
      return error.status === null
        ? "The World Builder service did not answer"
        : "The request was refused";
  }
}

function ErrorNote({ error, testId }: { error: PanelError; testId: string }) {
  return (
    <div
      className="wb-asst-error"
      role="alert"
      data-testid={testId}
      data-reason={error.reason ?? ""}
      data-status={error.status ?? ""}
    >
      <p className="wb-asst-error-lead">{errorLead(error)}</p>
      <p className="wb-asst-error-message">{error.message}</p>
      {error.reason === "assistant_busy" && (
        <p className="wb-asst-hint">Wait for the answer to the previous message, then send again.</p>
      )}
      {error.upstreamStatus !== null && (
        <p className="wb-asst-hint" data-testid="assistant-error-upstream-status">
          The endpoint answered HTTP {error.upstreamStatus}.
        </p>
      )}
      {error.upstreamDetail && (
        <pre className="wb-asst-error-detail" data-testid="assistant-error-upstream-detail">
          {error.upstreamDetail}
        </pre>
      )}
    </div>
  );
}

/** Why the panel shows the form after it was connected. */
type DropReason = "disconnected" | "dropped";

const DROP_NOTICE: Record<DropReason, string> = {
  disconnected: "Disconnected. The World Builder process dropped the key and the conversation.",
  dropped:
    "The assistant is no longer connected: the World Builder process holds no key for this session. Connect again to continue.",
};

export function AssistantPanel(props: AssistantPanelProps) {
  // Keyed by the session: another session starts from nothing (no
  // conversation, no typed key, no answer of a request still in flight).
  return <AssistantSessionPanel key={props.sessionId} {...props} />;
}

function AssistantSessionPanel({
  sessionId,
  assistant,
  onProposal,
  onChanged,
  mount,
}: AssistantPanelProps) {
  // What the service last said. Null until the first read answers.
  const [status, setStatus] = useState<AssistantStatus | null>(null);
  const [statusError, setStatusError] = useState<PanelError | null>(null);
  const [reading, setReading] = useState(true);
  const [notice, setNotice] = useState<string | null>(null);

  // The connection form. The key is not here: see `keyInput`.
  const [providerKind, setProviderKind] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [keyTyped, setKeyTyped] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [connectError, setConnectError] = useState<PanelError | null>(null);
  const keyInput = useRef<HTMLInputElement | null>(null);

  // The conversation of this page session.
  const [entries, setEntries] = useState<Entry[]>([]);
  const [earlierCount, setEarlierCount] = useState(0);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const [exchangeError, setExchangeError] = useState<PanelError | null>(null);
  const [proposalNotes, setProposalNotes] = useState<Record<string, ProposalNote>>({});

  const alive = useRef(true);
  const statusRef = useRef<AssistantStatus | null>(null);
  // Rises when the connection ends, so the answer of a message sent on the
  // ended connection is not shown.
  const connectionEpoch = useRef(0);
  const nextEntryId = useRef(1);
  const conversationEl = useRef<HTMLDivElement | null>(null);
  // App.tsx passes new functions on every render; effects must not depend on them.
  const onProposalRef = useRef(onProposal);
  const onChangedRef = useRef(onChanged);
  onProposalRef.current = onProposal;
  onChangedRef.current = onChanged;

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  /** Take a status the service answered. `drop` says why a connection that
   *  this page showed has ended. */
  const applyStatus = useCallback((next: AssistantStatus, drop: DropReason = "dropped") => {
    const previous = statusRef.current;
    statusRef.current = next;
    setStatus(next);
    setStatusError(null);
    const kinds = next.supported_provider_kinds ?? [];
    setProviderKind((current) =>
      kinds.includes(current) ? current : next.connected && next.provider_kind ? next.provider_kind : kinds[0] ?? "",
    );
    if (next.connected) {
      // Shown again in the form after a disconnect; component state only.
      if (next.base_url) setBaseUrl(next.base_url);
      if (next.model) setModel(next.model);
      const replaced =
        Boolean(previous?.connected) &&
        ((previous?.model ?? null) !== (next.model ?? null) ||
          (previous?.base_url ?? null) !== (next.base_url ?? null));
      if (replaced) {
        // Another connection took the place of the one this page talked to;
        // the service dropped that conversation with it.
        connectionEpoch.current += 1;
        setEntries([]);
        setProposalNotes({});
        setSending(false);
        setExchangeError(null);
      }
      if (!previous?.connected || replaced) {
        // Messages the service already holds for this connection (the page
        // was reloaded): the model reads them; this page cannot show them.
        setEarlierCount(next.message_count ?? 0);
        setNotice(null);
      }
      return;
    }
    if (previous?.connected) {
      connectionEpoch.current += 1;
      setEntries([]);
      setEarlierCount(0);
      setProposalNotes({});
      setSending(false);
      setExchangeError(null);
      setNotice(DROP_NOTICE[drop]);
    }
  }, []);

  const readStatus = useCallback(async () => {
    setReading(true);
    try {
      const next = await editorApi.assistantStatus(sessionId);
      if (alive.current) applyStatus(next);
    } catch (exc) {
      if (alive.current) setStatusError(toPanelError(exc));
    } finally {
      if (alive.current) setReading(false);
    }
  }, [sessionId, applyStatus]);

  useEffect(() => {
    void readStatus();
  }, [readStatus]);

  // The session state App.tsx holds disagrees with what this panel last read:
  // the process dropped the key, or a connection was made elsewhere.
  const sessionConnected = Boolean(assistant?.connected);
  const sessionModel = assistant?.model ?? null;
  const sessionBaseUrl = assistant?.base_url ?? null;
  useEffect(() => {
    const local = statusRef.current;
    if (!local) return;
    const differs =
      Boolean(local.connected) !== sessionConnected ||
      (sessionConnected &&
        ((sessionModel !== null && sessionModel !== (local.model ?? null)) ||
          (sessionBaseUrl !== null && sessionBaseUrl !== (local.base_url ?? null))));
    if (differs) void readStatus();
  }, [sessionConnected, sessionModel, sessionBaseUrl, readStatus]);

  // Keep the newest message in view.
  useEffect(() => {
    const el = conversationEl.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [entries, sending]);

  const connected = status ? Boolean(status.connected) : sessionConnected;
  const supportedKinds = status?.supported_provider_kinds ?? [];

  // ---------------------------------------------------------------- connect

  const missing: string[] = [];
  if (!providerKind) missing.push("provider kind");
  if (!baseUrl.trim()) missing.push("base URL");
  if (!keyTyped) missing.push("API key");
  if (!model.trim()) missing.push("model");
  const canConnect = missing.length === 0 && !connecting;

  // The key input is gone with the Assistant view: so is the mark that
  // something was typed in it.
  const drawn = mount !== null;
  useEffect(() => {
    if (!drawn) setKeyTyped(false);
  }, [drawn]);

  // Only whether something is typed, for the required-field hint; never the text.
  const noteKeyTyped = (e: SyntheticEvent<HTMLInputElement>) =>
    setKeyTyped(e.currentTarget.value.trim().length > 0);

  const onConnect = async (e: FormEvent) => {
    e.preventDefault();
    const field = keyInput.current;
    if (!field || !canConnect) return;
    // The one read of the key. The input is emptied before the request
    // leaves; `request` is the only thing that holds the key from here on and
    // it is dropped when this function returns.
    const request: AssistantConnectRequest = {
      provider_kind: providerKind,
      base_url: baseUrl.trim(),
      api_key: field.value.trim(),
      model: model.trim(),
    };
    field.value = "";
    setKeyTyped(false);
    if (!request.api_key) return;
    setConnecting(true);
    setConnectError(null);
    setNotice(null);
    try {
      const next = await editorApi.assistantConnect(sessionId, request);
      if (!alive.current) return;
      applyStatus(next);
      onChangedRef.current();
    } catch (exc) {
      if (!alive.current) return;
      setConnectError(withoutSecret(toPanelError(exc), request.api_key));
    } finally {
      request.api_key = "";
      if (alive.current) setConnecting(false);
    }
  };

  // ------------------------------------------------------------- disconnect

  const onDisconnect = async () => {
    if (disconnecting) return;
    setDisconnecting(true);
    setExchangeError(null);
    try {
      const next = await editorApi.assistantDisconnect(sessionId);
      if (!alive.current) return;
      applyStatus(next, "disconnected");
      onChangedRef.current();
    } catch (exc) {
      if (!alive.current) return;
      setExchangeError(toPanelError(exc));
      // Whether the key is still held is the service's to say.
      void readStatus();
    } finally {
      if (alive.current) setDisconnecting(false);
    }
  };

  // ---------------------------------------------------------------- message

  const send = async () => {
    const text = input.trim();
    if (!text || sending || disconnecting) return;
    const epoch = connectionEpoch.current;
    const userId = nextEntryId.current++;
    setEntries((prev) => [...prev, { id: userId, role: "user", text, failed: false }]);
    setInput("");
    setSending(true);
    setExchangeError(null);
    const current = () => alive.current && connectionEpoch.current === epoch;
    try {
      const result = await editorApi.assistantMessage(sessionId, text);
      if (!current()) return;
      const proposals = Array.isArray(result.proposals) ? result.proposals : [];
      const previewCalls = (Array.isArray(result.tool_calls) ? result.tool_calls : []).filter(
        (name) => name === PREVIEW_TOOL,
      ).length;
      const preview = result.preview ?? null;
      setEntries((prev) => [
        ...prev,
        {
          id: nextEntryId.current++,
          role: "assistant",
          text: typeof result.reply === "string" ? result.reply : "",
          proposals,
          openedPreviewId: preview ? preview.preview_id : null,
          openedFindings: preview ? previewFindingCounts(preview) : null,
          refusedBatches: Math.max(0, previewCalls - proposals.length),
          stopped: typeof result.stopped === "string" ? result.stopped : "completed",
        },
      ]);
      // The proposal goes to the ordinary preview dialog. Nothing is applied
      // until the user confirms there.
      if (preview) onProposalRef.current(preview);
    } catch (exc) {
      if (!current()) return;
      const error = toPanelError(exc);
      // The service keeps a refused message out of its conversation.
      setEntries((prev) => prev.map((e) => (e.id === userId ? { ...e, failed: true } : e)));
      // Back in the box for another try, unless something was typed meanwhile.
      setInput((typed) => (typed ? typed : text));
      setExchangeError(error);
      if (error.reason === "assistant_not_connected") void readStatus();
    } finally {
      if (current()) {
        setSending(false);
        // Also after a failure: the model may have made previews before it failed.
        onChangedRef.current();
      }
    }
  };

  const onInputKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
    e.preventDefault();
    void send();
  };

  // ----------------------------------------------------------------- review

  const review = async (previewId: string) => {
    setProposalNotes((prev) => ({ ...prev, [previewId]: { state: "opening", message: null } }));
    try {
      // Read from the service every time: it says whether the preview is
      // still pending, instead of a copy kept here going stale.
      const body = await editorApi.getPreview(sessionId, previewId);
      if (!alive.current) return;
      setProposalNotes((prev) => {
        const rest = { ...prev };
        delete rest[previewId];
        return rest;
      });
      onProposalRef.current(body);
    } catch (exc) {
      if (!alive.current) return;
      const error = toPanelError(exc);
      const note: ProposalNote =
        error.reason === "stale_preview"
          ? { state: "applied", message: "This preview was already applied to the draft." }
          : error.reason === "preview_not_found"
            ? {
                state: "gone",
                message:
                  "This preview is no longer pending in the session. Ask the assistant to propose it again.",
              }
            : { state: "error", message: error.message };
      setProposalNotes((prev) => ({ ...prev, [previewId]: note }));
      onChangedRef.current();
    }
  };

  // ----------------------------------------------------------------- render

  let body;
  if (!status) {
    body = statusError ? (
      <div className="wb-asst-block">
        <ErrorNote error={statusError} testId="assistant-status-error" />
        <button
          type="button"
          className="wb-asst-btn"
          data-testid="assistant-status-retry"
          disabled={reading}
          onClick={() => void readStatus()}
        >
          Read the status again
        </button>
      </div>
    ) : (
      <p className="wb-muted" data-testid="assistant-loading">
        Reading the assistant status…
      </p>
    );
  } else if (!connected) {
    body = (
      <form
        className="wb-asst-form"
        data-testid="assistant-form"
        autoComplete="off"
        noValidate
        onSubmit={(e) => void onConnect(e)}
      >
        {notice && (
          <p className="wb-asst-notice" role="status" data-testid="assistant-notice">
            {notice}
          </p>
        )}
        <p className="wb-asst-lead">
          Connect a model with your own key. The assistant proposes operations; you confirm each
          preview.
        </p>
        <label className="wb-asst-field">
          <span className="wb-asst-label">Provider kind</span>
          <select
            data-testid="assistant-provider"
            value={providerKind}
            disabled={connecting || supportedKinds.length === 0}
            onChange={(e) => setProviderKind(e.target.value)}
          >
            {supportedKinds.map((kind) => (
              <option key={kind} value={kind}>
                {kind}
              </option>
            ))}
          </select>
        </label>
        <label className="wb-asst-field">
          <span className="wb-asst-label">Base URL</span>
          <input
            type="url"
            data-testid="assistant-base-url"
            value={baseUrl}
            placeholder="https://host/v1"
            autoComplete="off"
            spellCheck={false}
            disabled={connecting}
            onChange={(e) => setBaseUrl(e.target.value)}
          />
        </label>
        <label className="wb-asst-field">
          <span className="wb-asst-label">API key</span>
          {/* Uncontrolled on purpose: see THE KEY in the header. */}
          <input
            ref={keyInput}
            type="password"
            data-testid="assistant-api-key"
            autoComplete="off"
            autoCapitalize="off"
            autoCorrect="off"
            spellCheck={false}
            data-1p-ignore="true"
            data-lpignore="true"
            data-bwignore="true"
            disabled={connecting}
            onInput={noteKeyTyped}
            onChange={noteKeyTyped}
            onBlur={noteKeyTyped}
          />
        </label>
        <label className="wb-asst-field">
          <span className="wb-asst-label">Model</span>
          <input
            type="text"
            data-testid="assistant-model"
            value={model}
            placeholder="model name"
            autoComplete="off"
            spellCheck={false}
            disabled={connecting}
            onChange={(e) => setModel(e.target.value)}
          />
        </label>
        <p className="wb-asst-hint" data-testid="assistant-key-note">
          The key is held by the local World Builder process for this session only. It is not
          written to the world file, the export, logs or the browser&apos;s storage. Disconnect,
          closing the session or stopping the process drops it.
        </p>
        <p className="wb-asst-hint">
          The process sends the world summary, the operation catalog, the diagnostics of this draft
          and your messages to the endpoint you name here, and to no other service.
        </p>
        {connectError && <ErrorNote error={connectError} testId="assistant-error" />}
        <div className="wb-asst-actions">
          <button
            type="submit"
            className="wb-asst-btn wb-asst-btn-primary"
            data-testid="assistant-connect"
            disabled={!canConnect}
          >
            {connecting ? "Connecting…" : "Connect"}
          </button>
          {missing.length > 0 && !connecting && (
            <span className="wb-asst-hint" data-testid="assistant-form-hint">
              Needed: {missing.join(", ")}.
            </span>
          )}
        </div>
      </form>
    );
  } else {
    body = (
      <div className="wb-asst-connected">
        <div className="wb-asst-statusbar">
          <p className="wb-asst-status" data-testid="assistant-status">
            <span className="wb-asst-dot" aria-hidden="true" />
            <span>Connected</span>
            <span className="wb-asst-status-part" data-testid="assistant-status-provider">
              {status.provider_kind ?? "—"}
            </span>
            <span className="wb-asst-status-part" data-testid="assistant-status-base-url">
              {status.base_url ?? "—"}
            </span>
            <span className="wb-asst-status-part" data-testid="assistant-status-model">
              {status.model ?? "—"}
            </span>
          </p>
          <button
            type="button"
            className="wb-asst-btn"
            data-testid="assistant-disconnect"
            disabled={disconnecting}
            title="Drop the key from the World Builder process"
            onClick={() => void onDisconnect()}
          >
            {disconnecting ? "Disconnecting…" : "Disconnect"}
          </button>
        </div>
        {status.key_scrubbed === false && (
          <p className="wb-asst-hint" data-testid="assistant-placeholder-key">
            The key is shorter than 8 characters, so it is treated as a placeholder for an endpoint
            that needs no key. It is not masked in replies.
          </p>
        )}
        <div
          className="wb-asst-conversation"
          role="log"
          aria-label="Conversation with the assistant"
          data-testid="assistant-conversation"
          ref={conversationEl}
        >
          {earlierCount > 0 && (
            <p className="wb-asst-hint" data-testid="assistant-earlier">
              The process holds {earlierCount} earlier {earlierCount === 1 ? "message" : "messages"}{" "}
              of this connection. The model still reads them; this page cannot show them.
              Disconnect to start over.
            </p>
          )}
          {entries.length === 0 && earlierCount === 0 && (
            <p className="wb-asst-hint" data-testid="assistant-empty">
              Describe the change you want. The assistant proposes a batch of operations as a
              preview; nothing changes until you confirm it.
            </p>
          )}
          {entries.map((entry) =>
            entry.role === "user" ? (
              <div
                key={entry.id}
                className={`wb-asst-msg wb-asst-msg-user${entry.failed ? " wb-asst-msg-failed" : ""}`}
                data-testid="assistant-message"
                data-role="user"
                data-failed={entry.failed ? "true" : "false"}
              >
                <span className="wb-asst-who">You</span>
                <p className="wb-asst-text">{entry.text}</p>
                {entry.failed && <span className="wb-asst-hint">Not delivered.</span>}
              </div>
            ) : (
              <div
                key={entry.id}
                className="wb-asst-msg wb-asst-msg-assistant"
                data-testid="assistant-message"
                data-role="assistant"
                data-stopped={entry.stopped}
              >
                <span className="wb-asst-who">Assistant</span>
                {entry.text ? (
                  <p className="wb-asst-text">{entry.text}</p>
                ) : (
                  <p className="wb-asst-hint">The model answered without text.</p>
                )}
                {entry.refusedBatches > 0 && (
                  <p className="wb-asst-hint" data-testid="assistant-refused-batches">
                    {entry.refusedBatches === 1
                      ? "1 batch the model proposed was refused by the editor; it made no preview."
                      : `${entry.refusedBatches} batches the model proposed were refused by the editor; they made no preview.`}
                  </p>
                )}
                {entry.proposals.length > 0 && (
                  <ul className="wb-asst-proposals" aria-label="Proposals of this answer">
                    {entry.proposals.map((proposal) => {
                      const note = proposalNotes[proposal.preview_id];
                      const closed = note?.state === "applied" || note?.state === "gone";
                      const codes = [...new Set(proposal.error_codes ?? [])];
                      const findings =
                        proposal.preview_id === entry.openedPreviewId ? entry.openedFindings : null;
                      const findingParts = findings
                        ? [
                            findings.routeMismatches > 0 &&
                              `${findings.routeMismatches} route warning${findings.routeMismatches === 1 ? "" : "s"}`,
                            findings.fixes > 0 &&
                              `${findings.fixes} companion fix${findings.fixes === 1 ? "" : "es"}`,
                            findings.offers > 0 &&
                              `${findings.offers} optional change${findings.offers === 1 ? "" : "s"}`,
                            findings.withheld > 0 &&
                              `${findings.withheld} fix${findings.withheld === 1 ? "" : "es"} not offered`,
                          ].filter((part): part is string => Boolean(part))
                        : [];
                      return (
                        <li
                          key={proposal.preview_id}
                          className="wb-asst-proposal"
                          data-testid="assistant-proposal"
                          data-preview-id={proposal.preview_id}
                          data-valid={proposal.valid ? "true" : "false"}
                          data-state={note?.state ?? "pending"}
                          data-opened={proposal.preview_id === entry.openedPreviewId ? "true" : "false"}
                        >
                          <div className="wb-asst-proposal-head">
                            <span
                              className={`wb-badge wb-badge-inline ${proposal.valid ? "wb-badge-ok" : "wb-badge-fail"}`}
                              data-testid="assistant-proposal-valid"
                            >
                              {proposal.valid ? "valid" : "has errors"}
                            </span>
                            <span className="wb-asst-proposal-ops" data-testid="assistant-proposal-operations">
                              {(proposal.operations ?? []).join(", ") || "no operations"}
                            </span>
                            <button
                              type="button"
                              className="wb-asst-btn"
                              data-testid="assistant-proposal-review"
                              disabled={closed || note?.state === "opening"}
                              onClick={() => void review(proposal.preview_id)}
                            >
                              Review
                            </button>
                          </div>
                          {codes.length > 0 && (
                            <p className="wb-asst-proposal-codes" data-testid="assistant-proposal-codes">
                              {codes.map((code) => (
                                <code key={code}>{code}</code>
                              ))}
                            </p>
                          )}
                          {findings && findingParts.length > 0 && (
                            <p
                              className="wb-asst-hint"
                              data-testid="assistant-proposal-findings"
                              data-route-mismatches={findings.routeMismatches}
                              data-companion-fixes={findings.fixes}
                              data-optional-changes={findings.offers}
                              data-withheld-fixes={findings.withheld}
                            >
                              {findingParts.join(", ")}: Review shows{" "}
                              {findings.routeMismatches +
                                findings.fixes +
                                findings.offers +
                                findings.withheld ===
                              1
                                ? "it"
                                : "them"}{" "}
                              in the preview.
                            </p>
                          )}
                          {note?.message && (
                            <p className="wb-asst-hint" data-testid="assistant-proposal-note">
                              {note.message}
                            </p>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            ),
          )}
          {sending && (
            <p className="wb-asst-busy" role="status" data-testid="assistant-busy">
              The assistant is working…
            </p>
          )}
        </div>
        {exchangeError && <ErrorNote error={exchangeError} testId="assistant-error" />}
        <div className="wb-asst-compose">
          <textarea
            className="wb-asst-input"
            data-testid="assistant-input"
            aria-label="Message to the assistant"
            rows={3}
            value={input}
            placeholder="Message the assistant. Enter sends, Shift+Enter starts a new line."
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onInputKeyDown}
          />
          <button
            type="button"
            className="wb-asst-btn wb-asst-btn-primary"
            data-testid="assistant-send"
            disabled={sending || disconnecting || !input.trim()}
            onClick={() => void send()}
          >
            {sending ? "Waiting…" : "Send"}
          </button>
        </div>
      </div>
    );
  }

  const panel = (
    <section
      className="wb-assistant"
      data-testid="assistant-panel"
      data-session-id={sessionId}
      data-connected={connected ? "true" : "false"}
      aria-busy={sending || connecting || disconnecting}
    >
      {body}
    </section>
  );
  // Drawn where it stands, into the element of the Assistant view, or not at
  // all while that view is closed (see `mount` in the header).
  if (mount === undefined) return panel;
  return mount === null ? null : createPortal(panel, mount);
}
