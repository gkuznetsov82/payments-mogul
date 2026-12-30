// Client of the editor session API (spec 97 §Session API): one function per
// route of engine/world_builder/editor/api.py. Every non-2xx answer is thrown
// as an `ApiRefusal` carrying the HTTP status and the parsed JSON body, so a
// caller can show the structured refusal (the refused operation and reason,
// the hard errors that stop an export, the save / discard / cancel choices).

import type {
  AssistantConnectRequest,
  AssistantMessageResult,
  AssistantStatus,
  Catalog,
  CloseResult,
  ConfirmTokenResult,
  DirtyChoice,
  DraftsResponse,
  ExportResult,
  InspectPayload,
  OperationCall,
  PreviewBody,
  Refusal,
  RefusalBody,
  SaveResult,
  SessionState,
} from "./editorTypes";

/** A structured refusal of the service: any non-2xx response. */
export class ApiRefusal extends Error {
  readonly status: number;
  /** The parsed JSON body, or null when the body was not JSON. */
  readonly body: RefusalBody | null;
  /** `body.reason`, e.g. `operation_refused`, `stale_preview`, `export_refused`. */
  readonly reason: string | null;

  constructor(status: number, body: RefusalBody | null, fallbackMessage: string) {
    const message =
      body && typeof body.message === "string" && body.message
        ? body.message
        : fallbackMessage;
    super(message);
    this.name = "ApiRefusal";
    this.status = status;
    this.body = body;
    this.reason = body && typeof body.reason === "string" ? body.reason : null;
  }

  /** The refused operation of a batch (HTTP 422 `operation_refused`). */
  get refusal(): Refusal | null {
    return this.body?.refusal ?? null;
  }
}

export function isApiRefusal(value: unknown): value is ApiRefusal {
  return value instanceof ApiRefusal;
}

async function request<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method };
  if (method === "POST") {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(body ?? {});
  }
  const res = await fetch(path, init);
  const text = await res.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = null;
    }
  }
  if (!res.ok) {
    const refusalBody =
      parsed && typeof parsed === "object" && !Array.isArray(parsed)
        ? (parsed as RefusalBody)
        : null;
    throw new ApiRefusal(
      res.status,
      refusalBody,
      `${method} ${path} failed: ${res.status}${text ? ` ${text.slice(0, 200)}` : ""}`,
    );
  }
  return parsed as T;
}

/** What `POST /session/open` opens: exactly one of the three, or an empty session. */
export interface OpenSource {
  yaml_text?: string;
  template?: string;
  draft_id?: string;
  label?: string;
}

const sid = (sessionId: string) => `/session/${encodeURIComponent(sessionId)}`;

export const editorApi = {
  openSession: (source: OpenSource = {}) =>
    request<SessionState>("POST", "/session/open", source),

  /** The draft the editor UI of this process has open; `session_id` null when none. */
  currentSession: () =>
    request<SessionState | { ok: boolean; session_id: null }>("GET", "/session/current"),

  getSession: (sessionId: string) => request<SessionState>("GET", sid(sessionId)),

  preview: (sessionId: string, operations: OperationCall[]) =>
    request<PreviewBody>("POST", `${sid(sessionId)}/preview`, { operations }),

  /** A pending preview, for example one the assistant or an MCP host proposed. */
  getPreview: (sessionId: string, previewId: string) =>
    request<PreviewBody>(
      "GET",
      `${sid(sessionId)}/preview/${encodeURIComponent(previewId)}`,
    ),

  apply: (sessionId: string, previewId: string) =>
    request<SessionState>("POST", `${sid(sessionId)}/apply`, { preview_id: previewId }),

  /** The user's confirmation of one preview, for an MCP host to pass to `apply_preview`. */
  confirmToken: (sessionId: string, previewId: string) =>
    request<ConfirmTokenResult>("POST", `${sid(sessionId)}/confirm-token`, {
      preview_id: previewId,
    }),

  undo: (sessionId: string) => request<SessionState>("POST", `${sid(sessionId)}/undo`),

  redo: (sessionId: string) => request<SessionState>("POST", `${sid(sessionId)}/redo`),

  /** The operation catalog; without a session, the catalog with blank-document helpers. */
  operations: (sessionId?: string | null) =>
    request<Catalog>("GET", sessionId ? `${sid(sessionId)}/operations` : "/operations"),

  save: (sessionId: string, label?: string) =>
    request<SaveResult>("POST", `${sid(sessionId)}/save`, label ? { label } : {}),

  drafts: () => request<DraftsResponse>("GET", "/drafts"),

  templates: () => request<{ ok?: boolean; templates: string[] }>("GET", "/templates"),

  exportYaml: (sessionId: string) =>
    request<ExportResult>("POST", `${sid(sessionId)}/export`),

  /** Without `onDirty`, a dirty session answers 409 `unsaved_changes`. */
  close: (sessionId: string, onDirty?: DirtyChoice, label?: string) =>
    request<CloseResult>("POST", `${sid(sessionId)}/close`, {
      ...(onDirty ? { on_dirty: onDirty } : {}),
      ...(label ? { label } : {}),
    }),

  inspect: (sessionId: string, nodeId: string) =>
    request<InspectPayload>(
      "GET",
      `${sid(sessionId)}/inspect?node_id=${encodeURIComponent(nodeId)}`,
    ),

  // ------------------------------------------------------------- assistant
  assistantStatus: (sessionId: string) =>
    request<AssistantStatus>("GET", `${sid(sessionId)}/assistant`),

  /** The key goes to the local service only; it is never stored by the page. */
  assistantConnect: (sessionId: string, connection: AssistantConnectRequest) =>
    request<AssistantStatus>("POST", `${sid(sessionId)}/assistant/connect`, connection),

  assistantMessage: (sessionId: string, text: string) =>
    request<AssistantMessageResult>("POST", `${sid(sessionId)}/assistant/message`, { text }),

  assistantDisconnect: (sessionId: string) =>
    request<AssistantStatus>("POST", `${sid(sessionId)}/assistant/disconnect`),
};

export type EditorApi = typeof editorApi;
