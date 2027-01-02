// The editor session of the page (spec 97 §Document model, §Session API).
//
// The hook holds what the service answered and nothing else: the session
// state (document, validation, analysis, undo depth, dirty flag), the
// operation catalog, and the preview that is open. It derives no validity of
// its own. After every confirmed batch, undo and redo the validation, the
// diagnostics and the graph are those of the new session state the service
// returned; a preview carries its own validation, shown in the preview dialog
// while the session document stays unchanged.

import { useCallback, useEffect, useRef, useState } from "react";

import { ApiRefusal, editorApi, type OpenSource } from "../lib/editorApi";
import { companionEntryName } from "../lib/editorFormat";
import type {
  Catalog,
  CloseResult,
  CompanionFix,
  DirtyChoice,
  DraftsResponse,
  ExportResult,
  OperationCall,
  PreviewBody,
  Refusal,
  SaveResult,
  SessionState,
} from "../lib/editorTypes";
import type { Diagnostic } from "../lib/types";

/** The preview the dialog shows: a proposed batch, or the refusal of one. */
export type PreviewState =
  | {
      kind: "proposed";
      /** The batch as submitted (the body repeats it). */
      operations: OperationCall[];
      body: PreviewBody;
      /** Set when Confirm answered 409 `stale_preview`: the draft moved on. */
      stale: string | null;
      /** Any other failure of Confirm. */
      error: string | null;
      /** The companion fixes the author added to this batch, in the order
       *  they were accepted. Their operations are the tail of `operations`. */
      acceptedFixes?: CompanionFix[];
    }
  | {
      kind: "refused";
      operations: OperationCall[];
      status: number;
      /** `operation_refused` for a batch that cannot be applied (HTTP 422). */
      reason: string | null;
      message: string;
      /** The refused operation, its reason and details; null for a session-level refusal. */
      refusal: Refusal | null;
    };

export type ExportOutcome =
  | { ok: true; result: ExportResult }
  | {
      ok: false;
      status: number;
      reason: string | null;
      message: string;
      /** The hard errors that stop the export (409 `export_refused`). */
      errors: Diagnostic[];
    };

export interface CloseOutcome {
  /** True when the session is closed (or there was none). */
  closed: boolean;
  /** True when the service asks: save, discard, or cancel. Nothing was closed. */
  needsChoice: boolean;
  choices: DirtyChoice[];
  saved: SaveResult | null;
}

export interface EditorSessionApi {
  session: SessionState | null;
  catalog: Catalog | null;
  templates: string[];
  /** The preview the dialog shows, or the refusal of the last batch. */
  currentPreview: PreviewState | null;
  busy: boolean;
  /** The last failure that is not a preview refusal (network, unknown session, ...). */
  error: string | null;
  clearError: () => void;

  /** Open a draft from YAML text, a template, a saved draft, or empty. */
  open: (source: OpenSource) => Promise<SessionState | null>;
  /** Read the session again (after the assistant or an MCP host changed it). */
  refresh: () => Promise<SessionState | null>;
  /** Apply a batch to a copy. The session document is unchanged. */
  preview: (operations: OperationCall[], options?: PreviewOptions) => Promise<PreviewState | null>;
  /** Show a preview the service already made (an assistant or MCP proposal).
   *  A preview that is open is the author's to confirm or cancel: the
   *  proposal does not replace it and stays pending in the session. True
   *  when the proposal is now the one shown. */
  showPreview: (body: PreviewBody) => boolean;
  /** Fetch a pending preview by id and show it. */
  openPendingPreview: (previewId: string) => Promise<PreviewState | null>;
  /** Add a companion fix of the open preview to its batch and preview again
   *  (spec 97 §Companion fixes): one preview of the open batch followed by the
   *  fix's operations. The new preview replaces the open one, whoever made
   *  that one; nothing is applied. Resolves to the new preview, or to null
   *  when there is none: the open preview then stays and says why. */
  acceptCompanionFix: (fix: CompanionFix) => Promise<PreviewState | null>;
  /** Confirm the open preview. Resolves to the new session state. */
  apply: () => Promise<SessionState | null>;
  /** This page's confirmation of the open preview, for an MCP host to pass to
   *  `apply_preview` in place of `confirm: true` (spec 101). */
  issueConfirmToken: () => Promise<string | null>;
  cancelPreview: () => void;
  undo: () => Promise<SessionState | null>;
  redo: () => Promise<SessionState | null>;
  saveDraft: (label?: string) => Promise<SaveResult | null>;
  listDrafts: () => Promise<DraftsResponse | null>;
  exportYaml: () => Promise<ExportOutcome | null>;
  /** Close the session. Without a choice a dirty session answers `needsChoice`. */
  close: (choice?: DirtyChoice) => Promise<CloseOutcome>;
}

export interface PreviewOptions {
  /** Asked when the batch is refused. True: the caller shows the refusal
   *  itself (the form the batch came from takes it back on the fields it
   *  names), so it is returned and not put in the preview dialog. */
  holdRefusal?: (refused: Extract<PreviewState, { kind: "refused" }>) => boolean;
}

export interface UseEditorSessionOptions {
  /** On mount, adopt the draft the editor UI of this process already has open
   *  (`GET /session/current`), so a page reload does not lose the session. */
  attachOnMount?: boolean;
}

/** A phrase with its first letter in upper case, to start a sentence with. */
function capitalized(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function messageOf(exc: unknown): string {
  if (exc instanceof Error) return exc.message;
  return String(exc);
}

const NOT_CLOSED: CloseOutcome = { closed: false, needsChoice: false, choices: [], saved: null };

export function useEditorSession(options: UseEditorSessionOptions = {}): EditorSessionApi {
  const { attachOnMount = true } = options;

  const [session, setSessionState] = useState<SessionState | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [templates, setTemplates] = useState<string[]>([]);
  const [currentPreview, setPreviewState] = useState<PreviewState | null>(null);
  const [busyCount, setBusyCount] = useState(0);
  const [error, setError] = useState<string | null>(null);

  // Refs mirror the state so the action callbacks stay stable and always act
  // on the latest session and preview.
  const sessionRef = useRef<SessionState | null>(null);
  const previewRef = useRef<PreviewState | null>(null);
  const mountedRef = useRef(true);

  const setSession = useCallback((next: SessionState | null) => {
    sessionRef.current = next;
    if (mountedRef.current) setSessionState(next);
  }, []);

  const setPreview = useCallback((next: PreviewState | null) => {
    previewRef.current = next;
    if (mountedRef.current) setPreviewState(next);
  }, []);

  const track = useCallback(async <T,>(work: () => Promise<T>): Promise<T> => {
    setBusyCount((n) => n + 1);
    try {
      return await work();
    } finally {
      if (mountedRef.current) setBusyCount((n) => Math.max(0, n - 1));
    }
  }, []);

  const fail = useCallback((exc: unknown) => {
    if (mountedRef.current) setError(messageOf(exc));
  }, []);

  /** The catalog carries helpers (unused ids) that follow the document. */
  const loadCatalog = useCallback(async (sessionId: string) => {
    try {
      const next = await editorApi.operations(sessionId);
      if (mountedRef.current && sessionRef.current?.session_id === sessionId) {
        setCatalog(next);
      }
    } catch (exc) {
      fail(exc);
    }
  }, [fail]);

  // ------------------------------------------------------------------ mount
  useEffect(() => {
    mountedRef.current = true;
    let cancelled = false;
    // Both probes are best-effort: the viewer of spec 74 works without them.
    editorApi
      .templates()
      .then((res) => {
        if (!cancelled && Array.isArray(res?.templates)) setTemplates(res.templates);
      })
      .catch(() => {});
    if (attachOnMount) {
      editorApi
        .currentSession()
        .then((res) => {
          if (cancelled || !res || !res.session_id) return;
          if (sessionRef.current) return; // the user already opened one
          const state = res as SessionState;
          setSession(state);
          void loadCatalog(state.session_id);
        })
        .catch(() => {});
    }
    return () => {
      cancelled = true;
      mountedRef.current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ---------------------------------------------------------------- actions
  const open = useCallback(
    (source: OpenSource) =>
      track(async () => {
        setError(null);
        try {
          const state = await editorApi.openSession(source);
          setPreview(null);
          setSession(state);
          await loadCatalog(state.session_id);
          return state;
        } catch (exc) {
          fail(exc);
          return null;
        }
      }),
    [track, setPreview, setSession, loadCatalog, fail],
  );

  const refresh = useCallback(
    () =>
      track(async () => {
        const current = sessionRef.current;
        if (!current) return null;
        try {
          const state = await editorApi.getSession(current.session_id);
          if (sessionRef.current?.session_id !== state.session_id) return null;
          setSession(state);
          if (state.revision !== current.revision) void loadCatalog(state.session_id);
          return state;
        } catch (exc) {
          fail(exc);
          return null;
        }
      }),
    [track, setSession, loadCatalog, fail],
  );

  const preview = useCallback(
    (operations: OperationCall[], options?: PreviewOptions) =>
      track(async () => {
        const current = sessionRef.current;
        if (!current) return null;
        setError(null);
        try {
          const body = await editorApi.preview(current.session_id, operations);
          const next: PreviewState = {
            kind: "proposed",
            operations,
            body,
            stale: null,
            error: null,
          };
          setPreview(next);
          return next;
        } catch (exc) {
          if (exc instanceof ApiRefusal) {
            const next: Extract<PreviewState, { kind: "refused" }> = {
              kind: "refused",
              operations,
              status: exc.status,
              reason: exc.reason,
              message: exc.message,
              refusal: exc.refusal,
            };
            if (!options?.holdRefusal?.(next)) setPreview(next);
            return next;
          }
          fail(exc);
          return null;
        }
      }),
    [track, setPreview, fail],
  );

  const showPreview = useCallback(
    (body: PreviewBody) => {
      // Read from the ref: the answer to a preview of the page may have
      // arrived in the same turn, before the page rendered it.
      if (previewRef.current) return false;
      setPreview({
        kind: "proposed",
        operations: body.operations ?? [],
        body,
        stale: null,
        error: null,
      });
      return true;
    },
    [setPreview],
  );

  const openPendingPreview = useCallback(
    (previewId: string) =>
      track(async () => {
        const current = sessionRef.current;
        if (!current) return null;
        try {
          const body = await editorApi.getPreview(current.session_id, previewId);
          const next: PreviewState = {
            kind: "proposed",
            operations: body.operations ?? [],
            body,
            stale: null,
            error: null,
          };
          setPreview(next);
          return next;
        } catch (exc) {
          fail(exc);
          return null;
        }
      }),
    [track, setPreview, fail],
  );

  const acceptCompanionFix = useCallback(
    (fix: CompanionFix) =>
      track(async () => {
        const current = sessionRef.current;
        const open_ = previewRef.current;
        if (!current || !open_ || open_.kind !== "proposed") return null;
        // Only a fix the open preview offers: the service found it for this batch.
        const offered = open_.body.companion_fixes.some((f) => f.fix_id === fix.fix_id);
        if (!offered) return null;
        const operations = [...open_.operations, ...fix.operations];
        try {
          const body = await editorApi.preview(current.session_id, operations);
          const next: PreviewState = {
            kind: "proposed",
            operations,
            body,
            stale: null,
            error: null,
            acceptedFixes: [...(open_.acceptedFixes ?? []), fix],
          };
          setPreview(next);
          return next;
        } catch (exc) {
          // The open preview is kept: it is still the service's answer to
          // the batch without the fix.
          setPreview({
            ...open_,
            error: `${capitalized(companionEntryName(fix))} was not added to the batch: ${messageOf(exc)}`,
          });
          return null;
        }
      }),
    [track, setPreview],
  );

  const apply = useCallback(
    () =>
      track(async () => {
        const current = sessionRef.current;
        const open_ = previewRef.current;
        if (!current || !open_ || open_.kind !== "proposed") return null;
        try {
          const state = await editorApi.apply(current.session_id, open_.body.preview_id);
          setPreview(null);
          setSession(state);
          void loadCatalog(state.session_id);
          return state;
        } catch (exc) {
          if (exc instanceof ApiRefusal && exc.reason === "stale_preview") {
            setPreview({ ...open_, stale: exc.message, error: null });
          } else {
            setPreview({ ...open_, error: messageOf(exc) });
          }
          return null;
        }
      }),
    [track, setPreview, setSession, loadCatalog],
  );

  const cancelPreview = useCallback(() => setPreview(null), [setPreview]);

  const issueConfirmToken = useCallback(
    () =>
      track(async () => {
        const current = sessionRef.current;
        const open_ = previewRef.current;
        if (!current || !open_ || open_.kind !== "proposed") return null;
        try {
          const res = await editorApi.confirmToken(current.session_id, open_.body.preview_id);
          return res.confirm_token;
        } catch (exc) {
          if (exc instanceof ApiRefusal && exc.reason === "stale_preview") {
            setPreview({ ...open_, stale: exc.message, error: null });
          } else {
            setPreview({ ...open_, error: messageOf(exc) });
          }
          return null;
        }
      }),
    [track, setPreview],
  );

  const step = useCallback(
    (direction: "undo" | "redo") =>
      track(async () => {
        const current = sessionRef.current;
        if (!current) return null;
        setError(null);
        try {
          const state =
            direction === "undo"
              ? await editorApi.undo(current.session_id)
              : await editorApi.redo(current.session_id);
          setSession(state);
          void loadCatalog(state.session_id);
          return state;
        } catch (exc) {
          fail(exc);
          return null;
        }
      }),
    [track, setSession, loadCatalog, fail],
  );

  const undo = useCallback(() => step("undo"), [step]);
  const redo = useCallback(() => step("redo"), [step]);

  const saveDraft = useCallback(
    (label?: string) =>
      track(async () => {
        const current = sessionRef.current;
        if (!current) return null;
        setError(null);
        try {
          const saved = await editorApi.save(current.session_id, label);
          // The dirty flag, the label and the draft id are the service's.
          const state = await editorApi.getSession(current.session_id);
          if (sessionRef.current?.session_id === state.session_id) setSession(state);
          return saved;
        } catch (exc) {
          fail(exc);
          return null;
        }
      }),
    [track, setSession, fail],
  );

  const listDrafts = useCallback(
    () =>
      track(async () => {
        try {
          return await editorApi.drafts();
        } catch (exc) {
          fail(exc);
          return null;
        }
      }),
    [track, fail],
  );

  const exportYaml = useCallback(
    () =>
      track(async (): Promise<ExportOutcome | null> => {
        const current = sessionRef.current;
        if (!current) return null;
        setError(null);
        try {
          const result = await editorApi.exportYaml(current.session_id);
          // An export counts as saved on the service; read the flag back.
          try {
            const state = await editorApi.getSession(current.session_id);
            if (sessionRef.current?.session_id === state.session_id) setSession(state);
          } catch {
            /* the export itself succeeded */
          }
          return { ok: true, result };
        } catch (exc) {
          if (exc instanceof ApiRefusal) {
            return {
              ok: false,
              status: exc.status,
              reason: exc.reason,
              message: exc.message,
              errors: Array.isArray(exc.body?.errors) ? exc.body.errors : [],
            };
          }
          fail(exc);
          return null;
        }
      }),
    [track, setSession, fail],
  );

  const close = useCallback(
    (choice?: DirtyChoice) =>
      track(async (): Promise<CloseOutcome> => {
        const current = sessionRef.current;
        if (!current) return { closed: true, needsChoice: false, choices: [], saved: null };
        // Cancel leaves the session open; there is nothing to tell the service.
        if (choice === "cancel") return NOT_CLOSED;
        setError(null);
        let result: CloseResult;
        try {
          result = await editorApi.close(current.session_id, choice);
        } catch (exc) {
          if (exc instanceof ApiRefusal && exc.reason === "unsaved_changes") {
            const offered = Array.isArray(exc.body?.choices)
              ? (exc.body.choices as DirtyChoice[])
              : (["save", "discard", "cancel"] as DirtyChoice[]);
            return { closed: false, needsChoice: true, choices: offered, saved: null };
          }
          if (exc instanceof ApiRefusal && exc.reason === "session_not_found") {
            // The process no longer has it (restarted); nothing is left to close.
            setPreview(null);
            setSession(null);
            setCatalog(null);
            return { closed: true, needsChoice: false, choices: [], saved: null };
          }
          fail(exc);
          return NOT_CLOSED;
        }
        if (!result.closed) return NOT_CLOSED;
        setPreview(null);
        setSession(null);
        setCatalog(null);
        return { closed: true, needsChoice: false, choices: [], saved: result.saved ?? null };
      }),
    [track, setPreview, setSession, fail],
  );

  const clearError = useCallback(() => setError(null), []);

  return {
    session,
    catalog,
    templates,
    currentPreview,
    busy: busyCount > 0,
    error,
    clearError,
    open,
    refresh,
    preview,
    showPreview,
    openPendingPreview,
    acceptCompanionFix,
    apply,
    issueConfirmToken,
    cancelPreview,
    undo,
    redo,
    saveDraft,
    listDrafts,
    exportYaml,
    close,
  };
}
