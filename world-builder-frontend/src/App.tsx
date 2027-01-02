// The World Builder page (chapter 104; spec 74 `v0_viewer`; spec 97
// `v0.5_editor`; ADR-0012 decision 39).
//
// The page is the chrome and six views: World, Graph, Kits, Checks,
// Assistant and Draft. One view is open at a time, uses the width under the
// chrome, and is the only one in the document. World is the home: it opens
// when a draft is opened and the page returns to it when the draft is
// closed. The open view, the selection and the graph viewport stay while the
// author switches views.
//
// This file holds what outlasts a view and wires the views to it:
//   - the editor session (hooks/useEditorSession.ts) and its flows: open,
//     close with the unsaved-changes question, save, export, preview,
//     confirm, undo and redo, the batch tray, the guided delete, the
//     proposals of the assistant;
//   - the viewer of spec 74 for pasted text with no session (Validate,
//     Normalize, Analyze on Draft), whose world World, Graph and Checks show;
//   - the graph model (views/useGraphModel.ts), with the page's one
//     selection and the viewport each graph was left at;
//   - which view is open, and the actions that go from one view to another
//     (views/useViewNavigation.ts): Open fields (Graph to World), Show on
//     graph (World and Checks to Graph), Open party (Checks to World).
// The views are in src/views/, the chrome in components/Chrome.tsx. The page
// derives no validity of its own: every verdict shown is the service's.

import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent } from "react";

import { AssistantPanel } from "./components/AssistantPanel";
import { BatchTray } from "./components/BatchTray";
import { Chrome } from "./components/Chrome";
import { DeleteDialog } from "./components/DeleteDialog";
import { DirtyDialog } from "./components/DirtyDialog";
import { DraftsDialog } from "./components/DraftsDialog";
import type { GraphCanvasHandle } from "./components/GraphCanvas";
import { Modal } from "./components/Modal";
import { OperationForm } from "./components/OperationForm";
import { PreviewDialog } from "./components/PreviewDialog";
import { useEditorSession, type ExportOutcome } from "./hooks/useEditorSession";
import { api } from "./lib/api";
import {
  batchWithChoice,
  continueDeleteFlow,
  resolveDeleteFlow,
  type DeleteFlow,
  type PendingChoice,
} from "./lib/deleteFlow";
import { textsOf } from "./lib/catalogSchema";
import type { OpenSource } from "./lib/editorApi";
import { downloadText, exportFileName } from "./lib/editorFormat";
import type {
  CatalogEntry,
  CompanionFix,
  DirtyChoice,
  DraftListing,
  EditorMode,
  OnReference,
  OperationCall,
  PreviewBody,
  Refusal,
  SaveResult,
} from "./lib/editorTypes";
import type { GroupState } from "./lib/formState";
import type { AnalysisReport } from "./lib/types";
import { AssistantView } from "./views/AssistantView";
import { ChecksView } from "./views/ChecksView";
import { DraftView, type DraftRunSummary } from "./views/DraftView";
import { GraphView } from "./views/GraphView";
import { KitsView } from "./views/KitsView";
import { Notices } from "./views/Notices";
import {
  BLANK_TEMPLATE,
  collectDiagnostics,
  emptyState,
  namesArguments,
  refusedSlot,
  ValidBadge,
  type DirtyPrompt,
  type FormState,
  type KnownHistory,
  type Mode,
  type PreviewOrigin,
  type RunState,
} from "./views/pageState";
import { nodeIdBeforeRename, renamedNodeId } from "./views/renames";
import { sectionNodeId } from "./views/sectionFields";
import { nodeIdsOfAnalysis, useGraphModel } from "./views/useGraphModel";
import { useViewNavigation } from "./views/useViewNavigation";
import { ViewTabs } from "./views/ViewTabs";
import { HOME_VIEW } from "./views/viewTypes";
import { WorldView } from "./views/WorldView";

import "./styles.css";
import "./views/views.css";

export { nodeIdBeforeRename, renamedNodeId };

export default function App() {
  const [yamlText, setYamlText] = useState<string>("");
  const [run, setRun] = useState<RunState>(emptyState());

  // Assistant: the element of the Assistant view the panel draws itself into.
  const [assistantSlot, setAssistantSlot] = useState<HTMLElement | null>(null);

  // ------------------------------------------------------------ editor state
  // The editor session of spec 97. While one is open, World, Graph, Checks,
  // the VALID / INVALID badge and the YAML of Draft show what the service
  // returned for the session; the page derives no validity itself.
  const editor = useEditorSession();
  const session = editor.session;
  const [editorMode, setEditorMode] = useState<EditorMode>("inspect");
  // The operation form that is open in a dialog, and the kit form that is
  // open in the Kits view. They are two forms: a kit being filled in stays
  // while the author opens another operation elsewhere.
  const [formState, setFormState] = useState<FormState | null>(null);
  const [kitForm, setKitForm] = useState<FormState | null>(null);
  // What the author typed in the kit form, kept while Kits is not the open
  // view (the form is not in the document then).
  const kitFormStateRef = useRef<{ nonce: number; state: GroupState } | null>(null);
  const [previewOrigin, setPreviewOrigin] = useState<PreviewOrigin>(null);
  const [dirtyPrompt, setDirtyPrompt] = useState<DirtyPrompt | null>(null);
  const [draftsState, setDraftsState] = useState<
    { drafts: DraftListing[] | null; directory: string | null } | null
  >(null);
  const [exportOutcome, setExportOutcome] = useState<ExportOutcome | null>(null);
  const [savedDraft, setSavedDraft] = useState<SaveResult | null>(null);
  const [labelDraft, setLabelDraft] = useState<string>("");
  const formNonceRef = useRef(0);
  // The guided delete the author is in (spec 97 §Delete): the flow last acted
  // on, and the path whose preview has been asked for.
  const [deleteFlow, setDeleteFlow] = useState<DeleteFlow | null>(null);
  const [deletePending, setDeletePending] = useState<PendingChoice | null>(null);
  // The batch tray: operations queued to be previewed together, in order.
  // Some operations are refused unless a companion is in the same batch, and
  // a form previews one operation. `trayPreviewOpen` is true while the open
  // preview is the tray's: confirming it empties the tray, cancelling or a
  // refusal keeps it.
  const [batch, setBatch] = useState<OperationCall[]>([]);
  const [trayPreviewOpen, setTrayPreviewOpen] = useState(false);
  // The tray as last rendered: the answer to a preview of the batch is the
  // tray's only while the tray still is the batch that was sent.
  const batchRef = useRef(batch);
  batchRef.current = batch;
  // The preview that was last confirmed: its graph diff and rebound list say
  // where a renamed node went (read when the revision it made is rendered).
  const confirmedPreviewRef = useRef<PreviewBody | null>(null);
  // What the page knows of the top of the draft's undo and redo stacks: the
  // previews it confirmed itself, newest last, for one revision of one
  // session. An undo or a redo of a batch the page holds the preview of can
  // follow a renamed node to its other id (`stepHistory`). The service does
  // not say which batch an undo took back, so this is trusted only while the
  // revision is the one the page left the draft at; anything else that moved
  // the draft (the assistant, an MCP host, a reopened draft's own history)
  // makes the page know nothing, and then nothing is followed.
  const knownHistoryRef = useRef<KnownHistory | null>(null);

  const graphRef = useRef<GraphCanvasHandle>(null);

  // The viewer of spec 74 shows what Validate / Normalize / Analyze returned
  // for the pasted text; an open session replaces that with its own reports.
  const analysis = session ? session.analysis : run.analysis;
  const validation = session ? session.validation : run.validation;
  const effectiveYaml = session ? session.document.yaml_text : yamlText;

  // The graph model: what Graph shows, the page's one selection, and the
  // viewport each graph was left at. It is held here so it outlasts Graph.
  const graph = useGraphModel(analysis);
  const selectedNodeId = graph.selectedNodeId;
  const knownNodeIds = graph.knownNodeIds;

  // Live after every confirm, undo and redo: they are the session state's.
  const allDiagnostics = useMemo(
    () => collectDiagnostics(analysis, validation, Boolean(session)),
    [analysis, validation, session],
  );

  // Which view is open, and the moves from one view to another (Open fields,
  // Show on graph, Open party).
  const nav = useViewNavigation(graph, allDiagnostics);
  const { openView, setOpenView, activeSection } = nav;

  // A new analysis with no session open (the viewer of spec 74) is another
  // world: the viewports its graphs were left at say nothing about it.
  const viewerAnalysisRef = useRef<AnalysisReport | null>(null);
  if (viewerAnalysisRef.current !== run.analysis) {
    viewerAnalysisRef.current = run.analysis;
    if (run.analysis && !session) graph.forgetViewport();
  }

  // After a confirmed batch, an undo, a redo or a refresh the page shows
  // another revision of the draft, and the selection must name a node that is
  // still there. A renamed node is followed to its new id when the confirmed
  // preview says where it went; any other selection of a node that is gone is
  // cleared (an undo or a redo of a rename the page confirmed selects the
  // node under its other id afterwards: `stepHistory`). This is settled while
  // rendering the new revision (React renders again at once with the new
  // selection), so World never asks for, or describes, an entity the draft
  // no longer has.
  const [reconciled, setReconciled] = useState<{ sessionId: string; revision: number } | null>(
    null,
  );
  if (
    session &&
    (reconciled?.sessionId !== session.session_id || reconciled.revision !== session.revision)
  ) {
    setReconciled({ sessionId: session.session_id, revision: session.revision });
    if (
      reconciled?.sessionId === session.session_id &&
      selectedNodeId &&
      !knownNodeIds.has(selectedNodeId)
    ) {
      const applied = confirmedPreviewRef.current;
      const followed =
        applied && applied.preview_id === session.applied_preview_id
          ? renamedNodeId(selectedNodeId, applied, knownNodeIds)
          : null;
      graph.followSelection(
        selectedNodeId,
        followed,
        false,
        graph.focusedNodeId === selectedNodeId,
      );
      nav.clearFieldFocus();
    }
  }


  // -------------------------------------------------- run handlers
  async function runOp(op: Mode) {
    const yamlText = effectiveYaml;
    if (!yamlText.trim()) {
      setRun((r) => ({ ...r, serverError: "No YAML to send" }));
      return;
    }
    setRun((r) => ({ ...r, busy: true, mode: op, serverError: null }));
    try {
      const next = { ...run, busy: false, mode: op, serverError: null, text: yamlText };
      next.analysis = await api.analyze(yamlText);
      if (op === "validate") {
        next.validation = await api.validate(yamlText);
      } else if (op === "normalize") {
        next.normalization = await api.normalize(yamlText);
      }
      setRun(next);
      // Pipeline scope defaults to aggregate (spec 74 §Pipeline scope UX);
      // we never auto-switch to a single profile.
    } catch (exc) {
      setRun((r) => ({
        ...r,
        busy: false,
        serverError: exc instanceof Error ? exc.message : String(exc),
      }));
    }
  }

  async function handleFileChange(e: ChangeEvent<HTMLInputElement>) {
    const input = e.target;
    const file = input.files?.[0];
    if (!file) return;
    const text = await file.text();
    // The input is emptied once the file is read. It would otherwise keep
    // showing a file that a cancelled load never opened, and the browser
    // sends no change event for the same file chosen again.
    input.value = "";
    // Loading a file opens it as a draft (spec 97 §Document model). The text
    // also stays on Draft, so the viewer flow of spec 74 works on it whether
    // or not the session opens.
    await closeSessionThen(`Loading ${file.name} replaces it.`, async () => {
      setYamlText(text);
      await openSource({ yaml_text: text, label: file.name }, text);
    });
  }

  // -------------------------------------------------- editor session handlers
  function resetPageState() {
    graph.reset();
    nav.reset();
  }

  /** Open a draft. A session that is already open must be closed first
   *  (`closeSessionThen`), so nothing is discarded without asking. World is
   *  the view that opens with a draft (chapter 104). */
  async function openSource(source: OpenSource, fallbackText?: string) {
    const state = await editor.open(source);
    if (state) {
      resetPageState();
      setYamlText(state.document.yaml_text);
      setOpenView(HOME_VIEW);
    } else if (fallbackText !== undefined) {
      setYamlText(fallbackText);
    }
    return state;
  }

  /** Close the open session, asking save / discard / cancel while it is dirty,
   *  then run `next`. With no session `next` runs at once. */
  async function closeSessionThen(reason: string, next: DirtyPrompt["next"]) {
    const open = editor.session;
    if (!open) {
      await next?.();
      return;
    }
    const outcome = await editor.close();
    if (outcome.needsChoice) {
      setDirtyPrompt({ reason, next });
      return;
    }
    if (outcome.closed) {
      afterSessionClosed(open.document.yaml_text);
      await next?.();
    }
  }

  function afterSessionClosed(lastText: string) {
    // The text stays on Draft, so the viewer can still work on it. Closing
    // the draft returns the page to World.
    setYamlText(lastText);
    setFormState(null);
    setKitForm(null);
    setPreviewOrigin(null);
    setExportOutcome(null);
    setSavedDraft(null);
    setOpenView(HOME_VIEW);
  }

  async function handleDirtyChoice(choice: DirtyChoice) {
    const prompt = dirtyPrompt;
    const open = editor.session;
    if (choice === "cancel" || !open) {
      // Cancel leaves the session open and drops what was about to happen.
      setDirtyPrompt(null);
      return;
    }
    const outcome = await editor.close(choice);
    if (!outcome.closed) return;
    setDirtyPrompt(null);
    afterSessionClosed(open.document.yaml_text);
    await prompt?.next?.();
  }

  function handleNewWorld() {
    void closeSessionThen("A new world replaces it.", async () => {
      await openSource({ template: BLANK_TEMPLATE });
    });
  }

  function handleOpenTemplate(template: string) {
    if (!template) return;
    void closeSessionThen(`Opening ${template} replaces it.`, async () => {
      await openSource({ template });
    });
  }

  function handleOpenText() {
    const text = yamlText;
    if (session || !text.trim()) return;
    void openSource({ yaml_text: text });
  }

  async function handleSaveDraft() {
    if (!session) return;
    const label = labelDraft.trim();
    const saved = await editor.saveDraft(label && label !== session.label ? label : undefined);
    setSavedDraft(saved);
    setExportOutcome(null);
  }

  async function handleReopenDraft() {
    setDraftsState({ drafts: null, directory: null });
    const listing = await editor.listDrafts();
    setDraftsState(
      listing ? { drafts: listing.drafts, directory: listing.directory } : null,
    );
  }

  function handleChooseDraft(draftId: string) {
    setDraftsState(null);
    void closeSessionThen("Reopening a draft replaces it.", async () => {
      await openSource({ draft_id: draftId });
    });
  }

  async function handleExport() {
    if (!session) return;
    const label = session.label;
    const outcome = await editor.exportYaml();
    setSavedDraft(null);
    setExportOutcome(outcome);
    if (outcome?.ok) downloadText(exportFileName(label), outcome.result.normalized_yaml);
  }

  function handleCloseSession() {
    void closeSessionThen("", null);
  }

  /** The entry of the catalog for one operation or kit. */
  const catalogEntryOf = useCallback(
    (op: string): CatalogEntry | undefined =>
      editor.catalog
        ? [...editor.catalog.operations, ...editor.catalog.kits].find((e) => e.name === op)
        : undefined,
    [editor.catalog],
  );

  /** Open the form for one operation of the catalog in a dialog (the path
   *  the operation catalogue, the graph actions, the entity forms and the
   *  batch tray go through). */
  const openOperation = useCallback(
    (
      op: string,
      args?: Record<string, unknown>,
      refusal?: Refusal | null,
      traySlot?: number | null,
    ) => {
      const entry = catalogEntryOf(op);
      if (!entry) return;
      formNonceRef.current += 1;
      setFormState({
        entry,
        initialValues: args ?? {},
        nonce: formNonceRef.current,
        refusal: refusal ?? null,
        traySlot: traySlot ?? null,
      });
    },
    [catalogEntryOf],
  );

  /** Open the form of a kit in the Kits view (chapter 104 §Kits): the form
   *  is part of that view, not a dialog. */
  const openKitForm = useCallback(
    (op: string, args?: Record<string, unknown>, refusal?: Refusal | null) => {
      const entry = catalogEntryOf(op);
      if (!entry) return;
      formNonceRef.current += 1;
      kitFormStateRef.current = null;
      setKitForm({
        entry,
        initialValues: args ?? {},
        nonce: formNonceRef.current,
        refusal: refusal ?? null,
        traySlot: null,
      });
    },
    [catalogEntryOf],
  );

  /** Preview a batch. The preview dialog opens on the result or the refusal;
   *  the session document is unchanged until Confirm. */
  async function previewOperations(operations: OperationCall[]) {
    setTrayPreviewOpen(false);
    setPreviewOrigin(null);
    const result = await editor.preview(operations);
    if (result) setFormState(null);
  }

  /** Preview the operation of an open form: the dialog's, or the kit form of
   *  the Kits view. A proposal opens in the preview dialog and the form
   *  closes. A refusal that asks for an argument of the call (a missing
   *  argument or money fact, with the candidates it lists) goes back to the
   *  form, which stays open on those fields with what the author typed. Any
   *  other refusal is the preview dialog's. */
  async function previewFromForm(call: OperationCall, from: "dialog" | "kit") {
    const setForm = from === "kit" ? setKitForm : setFormState;
    setTrayPreviewOpen(false);
    const result = await editor.preview([call], {
      holdRefusal: (refused) => refusedSlot(refused.refusal, [call]) !== null,
    });
    if (!result) return;
    if (result.kind === "refused" && refusedSlot(result.refusal, [call]) !== null) {
      const refusal = result.refusal;
      setForm((open) => (open && open.entry.name === call.op ? { ...open, refusal } : open));
      return;
    }
    setPreviewOrigin(from === "kit" ? "kit" : null);
    setForm(null);
  }

  /** The place of a refused batch whose form can take the refusal back: the
   *  operation there is one the catalog has a form for. */
  function formSlotOf(refusal: Refusal | null | undefined, operations: OperationCall[]): number | null {
    const slot = refusedSlot(refusal, operations);
    if (slot === null) return null;
    return catalogEntryOf(operations[slot].op) ? slot : null;
  }

  /** Preview the queued operations as one batch, in the order of the tray.
   *  A proposal, and any refusal about the batch as a whole, opens in the
   *  preview dialog. A refusal that asks for an argument of one queued
   *  operation (a missing argument or money fact, with the candidates that
   *  exist at that point of the batch) opens that operation's form on the
   *  fields it names; the form writes the answer back into the same place of
   *  the tray (spec 97 §Editor UI, §Fitting kits to existing routes). */
  async function previewBatch(operations: OperationCall[] = batch) {
    if (operations.length === 0) return;
    setPreviewOrigin(null);
    // A place of the batch that was sent is a place of the tray only while
    // the tray is still that batch. When it changed meanwhile, the answer is
    // shown as the preview of the batch that was sent, and is not the tray's:
    // no form is opened on a place of it, and confirming does not empty it.
    const answered: { slot: number | null; tray: boolean } = { slot: null, tray: true };
    const result = await editor.preview(operations, {
      holdRefusal: (refused) => {
        answered.tray = batchRef.current === operations;
        answered.slot = answered.tray ? formSlotOf(refused.refusal, operations) : null;
        return answered.slot !== null;
      },
    });
    if (!result) return;
    if (result.kind !== "refused") answered.tray = batchRef.current === operations;
    const slot = answered.slot;
    if (result.kind === "refused" && slot !== null) {
      const call = operations[slot];
      const refusal = result.refusal;
      setTrayPreviewOpen(false);
      if (formState && formState.traySlot === slot && formState.entry.name === call.op) {
        // The form the batch was previewed from stays open with what was typed.
        setFormState((open) => (open && open.traySlot === slot ? { ...open, refusal } : open));
      } else {
        openOperation(call.op, call.args ?? {}, refusal, slot);
      }
      return;
    }
    setFormState(null);
    setTrayPreviewOpen(answered.tray);
  }

  /** The form of a queued operation was submitted: its result replaces the
   *  operation in the tray. */
  function writeTraySlot(slot: number, call: OperationCall): OperationCall[] {
    const next = batch.map((queued, i) => (i === slot ? call : queued));
    batchRef.current = next;
    setBatch(next);
    return next;
  }

  /** A preview the page did not ask for (a proposal of the assistant) is
   *  shown in the preview dialog. It never replaces or covers what the
   *  author has open: while a preview, an operation form, the kit form of
   *  the open Kits view, the drafts list or the unsaved-changes question is
   *  open, the proposal stays pending in the session, and the page lists it
   *  among the batches that wait (the session is read again after every
   *  exchange with the assistant). A proposal is never the tray's preview. */
  function showProposal(body: PreviewBody) {
    const kitFormShown = kitForm !== null && openView === "kits";
    if (formState !== null || kitFormShown || draftsState !== null || dirtyPrompt !== null) return;
    if (editor.showPreview(body)) {
      setTrayPreviewOpen(false);
      setPreviewOrigin(null);
    }
  }

  /** Open a batch that waits for the author (the list of pending previews).
   *  It is not the tray's preview. */
  async function openPending(previewId: string) {
    setTrayPreviewOpen(false);
    setPreviewOrigin(null);
    await editor.openPendingPreview(previewId);
  }

  /** Confirm the open preview. The tray empties when the preview was its own. */
  async function confirmPreview() {
    const open = editor.currentPreview;
    confirmedPreviewRef.current = open?.kind === "proposed" ? open.body : null;
    const fromTray = trayPreviewOpen;
    const body = confirmedPreviewRef.current;
    const state = await editor.apply();
    if (!state) return;
    // The batch is now the top of the undo stack, and nothing can be redone.
    // What the page knew below it still holds when the preview was made on
    // the revision the page knew (a stale preview is refused by the service).
    const known = knownHistoryRef.current;
    const below =
      known && body && known.sessionId === state.session_id && known.revision === body.base_revision
        ? known.undo
        : [];
    knownHistoryRef.current =
      body && state.applied_preview_id === body.preview_id
        ? { sessionId: state.session_id, revision: state.revision, undo: [...below, body], redo: [] }
        : null;
    setTrayPreviewOpen(false);
    setPreviewOrigin(null);
    if (fromTray) setBatch([]);
  }

  /** Undo or redo the last batch. When the selected node is gone afterwards
   *  and the batch was a rename of it, the selection follows the node to its
   *  other id. That is done only for a batch the page holds the confirmed
   *  preview of (`knownHistoryRef`); otherwise the selection of a node that
   *  is gone is cleared, as for any other revision (see `reconciled`). */
  async function stepHistory(direction: "undo" | "redo") {
    const before = editor.session;
    if (!before) return;
    const selected = selectedNodeId;
    const focused = graph.focusedNodeId;
    const known = knownHistoryRef.current;
    const usable =
      known !== null &&
      known.sessionId === before.session_id &&
      known.revision === before.revision;
    const stack = usable ? (direction === "undo" ? known.undo : known.redo) : [];
    const body = stack.length > 0 ? stack[stack.length - 1] : null;
    const state = direction === "undo" ? await editor.undo() : await editor.redo();
    if (!state) return;
    // One step of this page and nothing else moved the draft: the service
    // counts one revision for it.
    if (
      !known ||
      !body ||
      state.session_id !== before.session_id ||
      state.revision !== before.revision + 1
    ) {
      knownHistoryRef.current = null;
      return;
    }
    knownHistoryRef.current =
      direction === "undo"
        ? { ...known, revision: state.revision, undo: known.undo.slice(0, -1), redo: [...known.redo, body] }
        : { ...known, revision: state.revision, undo: [...known.undo, body], redo: known.redo.slice(0, -1) };
    if (!selected) return;
    const present = nodeIdsOfAnalysis(state.analysis);
    if (present.has(selected)) return;
    const other =
      direction === "undo"
        ? nodeIdBeforeRename(selected, body, present)
        : renamedNodeId(selected, body, present);
    if (!other) return;
    // The render of the new revision may already have cleared the selection;
    // a selection the author made meanwhile is left alone.
    graph.followSelection(selected, other, true, focused === selected);
  }

  /** Close the preview dialog. Nothing is applied; the tray keeps its batch. */
  function cancelPreview() {
    setTrayPreviewOpen(false);
    setPreviewOrigin(null);
    editor.cancelPreview();
  }

  /** The author accepted a companion fix of the open preview (spec 97
   *  §Companion fixes): preview the same batch with the fix's operations
   *  added. The new preview replaces the open one, so Confirm applies the
   *  batch and the fix as one batch. When the batch is the tray's, the tray
   *  takes the fix too: it stays the batch the dialog shows, and Cancel
   *  keeps what the author accepted. */
  async function acceptCompanionFix(fix: CompanionFix) {
    const fromTray = trayPreviewOpen;
    const next = await editor.acceptCompanionFix(fix);
    if (next && fromTray) setBatch(next.operations);
  }

  /** A refusal named a companion operation: queue what was refused (the tray
   *  already holds it when the preview was the tray's) and open the
   *  companion's form, whose "Add to batch" puts it in the same batch. When
   *  the refusal says what the companion must write (`details.expected`), the
   *  form starts from those of its values that are arguments of the companion. */
  function addCompanionToBatch(companion: string) {
    const open = editor.currentPreview;
    if (!open || open.kind !== "refused") return;
    if (!trayPreviewOpen) setBatch((queued) => [...queued, ...open.operations]);
    const entry = catalogEntryOf(companion);
    const expected = open.refusal?.details?.expected;
    const args: Record<string, unknown> = {};
    if (entry && expected !== null && typeof expected === "object" && !Array.isArray(expected)) {
      for (const [name, value] of Object.entries(expected as Record<string, unknown>)) {
        if (name in entry.arguments.properties) args[name] = value;
      }
    }
    cancelPreview();
    openOperation(companion, args);
  }

  function handleEditArguments() {
    const open = editor.currentPreview;
    if (!open || open.operations.length !== 1) return;
    const call = open.operations[0];
    // A refusal that names arguments of the call goes with it: the form marks
    // those fields and says what was refused.
    const refusal = open.kind === "refused" && namesArguments(open.refusal) ? open.refusal : null;
    // The one operation of the tray is edited in its place of the tray.
    const slot = trayPreviewOpen && batch.length === 1 ? 0 : null;
    const fromKit = previewOrigin === "kit";
    cancelPreview();
    if (fromKit && slot === null && catalogEntryOf(call.op)?.kit) {
      // The kit form comes back where it was filled in: the Kits view.
      openKitForm(call.op, call.args ?? {}, refusal);
      setOpenView("kits");
      return;
    }
    openOperation(call.op, call.args ?? {}, refusal, slot);
  }

  /** A delete was refused while references remain, and the author chose how
   *  to settle them: preview the same batch with that path (spec 97 §Delete).
   *  Nothing is deleted here. A proposed batch opens in the preview dialog and
   *  waits for Confirm; a refusal keeps the delete dialog open on it. */
  async function handleDeleteChoice(onReference: OnReference, rebindMap?: Record<string, unknown>) {
    const flow = activeDeleteFlow;
    if (!flow) return;
    const pending: PendingChoice = {
      operations: batchWithChoice(flow, onReference, rebindMap),
      onReference,
      rebindMap: rebindMap ?? null,
    };
    setDeleteFlow(flow);
    setDeletePending(pending);
    const result = await editor.preview(pending.operations);
    setDeleteFlow(continueDeleteFlow(flow, pending, result));
    setDeletePending(null);
  }

  function downloadNormalized() {
    const norm = run.normalization?.normalized_yaml;
    if (!norm) return;
    const blob = new Blob([norm], { type: "text/yaml" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "world-config.normalized.yaml";
    a.click();
    URL.revokeObjectURL(url);
  }

  // The queued batch and the kit form belong to the draft they were made for.
  useEffect(() => {
    setBatch([]);
    setTrayPreviewOpen(false);
    setKitForm(null);
    setPreviewOrigin(null);
  }, [session?.session_id]);

  // The label field follows the session; Save draft sends it when it differs.
  useEffect(() => {
    setLabelDraft(session?.label ?? "");
  }, [session?.session_id, session?.label]);

  // A viewer run and an export result describe one document; they are stale
  // once the session document changes.
  useEffect(() => {
    setRun(emptyState());
    setExportOutcome(null);
  }, [session?.session_id, session?.revision]);

  // The browser's own prompt when the page is left with unsaved changes.
  const sessionDirty = Boolean(session?.dirty);
  useEffect(() => {
    if (!sessionDirty) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [sessionDirty]);

  // The assistant or an MCP host may have changed the draft while the page
  // was in the background.
  const sessionId = session?.session_id ?? null;
  const refreshSession = editor.refresh;
  useEffect(() => {
    if (!sessionId) return;
    const onFocus = () => void refreshSession();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [sessionId, refreshSession]);

  const currentPreview = editor.currentPreview;
  // The guided delete the page is in: a refused delete that still has
  // references, and every later refusal of a path the author chose for it.
  const activeDeleteFlow = useMemo(
    () => resolveDeleteFlow(deleteFlow, deletePending, currentPreview, editor.catalog),
    [deleteFlow, deletePending, currentPreview, editor.catalog],
  );
  // A diagnostic's field is open only in Edit, and only while what it names
  // is what World shows: the selected node, or the open config section.
  const shownInWorld =
    selectedNodeId ?? (activeSection !== null ? sectionNodeId(activeSection) : null);
  const activeFieldFocus =
    editorMode === "edit" && nav.fieldFocus && nav.fieldFocus.nodeId === shownInWorld
      ? nav.fieldFocus
      : null;
  const canEditArguments =
    currentPreview !== null &&
    currentPreview.operations.length === 1 &&
    (currentPreview.kind === "refused" || currentPreview.body.origin === "ui") &&
    Boolean(catalogEntryOf(currentPreview.operations[0].op));

  // The ids the other queued operations name: an unused id a form offers is
  // none of them, or the batch would be refused for an id used twice.
  const formSlot = formState?.traySlot ?? null;
  const reservedIds = useMemo(() => {
    const ids = new Set<string>();
    batch.forEach((call, index) => {
      if (index !== formSlot) textsOf(call.args ?? {}, ids);
    });
    return ids;
  }, [batch, formSlot]);
  const queuedIds = useMemo(() => {
    const ids = new Set<string>();
    batch.forEach((call) => textsOf(call.args ?? {}, ids));
    return ids;
  }, [batch]);

  const catalogNames = useMemo(
    () =>
      new Set(
        editor.catalog
          ? [...editor.catalog.operations, ...editor.catalog.kits].map((e) => e.name)
          : [],
      ),
    [editor.catalog],
  );

  const validBadge = (
    <ValidBadge sessionValidation={session ? session.validation : null} run={run} paneText={yamlText} />
  );

  // The document whose config sections World lists: the parsed draft of the
  // session.
  const worldDocument = session ? session.document.parsed : null;

  // What the last viewer run answered, while it is about the text on Draft.
  const lastRun: DraftRunSummary | null =
    run.mode !== null && run.analysis !== null && (session !== null || run.text === yamlText)
      ? {
          mode: run.mode,
          valid: run.analysis.valid,
          nodes: run.analysis.graph.nodes.length,
          diagnostics: collectDiagnostics(run.analysis, run.validation, false).length,
        }
      : null;

  const errorCount = allDiagnostics.filter((d) => d.severity === "error").length;

  // Applying a kit is an Edit action: the kit form is shown in Edit only.
  const kitFormNode =
    session && editorMode === "edit" && kitForm ? (
      <OperationForm
        key={`${kitForm.entry.name}-${kitForm.nonce}`}
        presentation="inline"
        entry={kitForm.entry}
        initialValues={kitForm.initialValues}
        savedState={
          kitFormStateRef.current?.nonce === kitForm.nonce ? kitFormStateRef.current.state : null
        }
        onStateChange={(state) => {
          kitFormStateRef.current = { nonce: kitForm.nonce, state };
        }}
        references={editor.catalog?.helpers.references ?? null}
        suggestedIds={editor.catalog?.helpers.suggested_ids ?? null}
        refusal={kitForm.refusal}
        reserved={queuedIds}
        busy={editor.busy}
        onSubmit={(call) => void previewFromForm(call, "kit")}
        onAddToBatch={(call) => {
          setBatch((queued) => [...queued, call]);
          setKitForm(null);
        }}
        onCancel={() => setKitForm(null)}
      />
    ) : null;

  return (
    <div
      className="wb-app"
      data-testid="wb-app"
      data-view={openView}
      data-view-mode={graph.viewMode}
      data-mode={editorMode}
    >
      <Chrome
        session={session}
        mode={editorMode}
        onModeChange={setEditorMode}
        busy={editor.busy}
        status={run.busy || editor.busy ? "running…" : run.mode ? `last: ${run.mode}` : "idle"}
        serverError={run.serverError}
        editorError={editor.error}
        onDismissEditorError={editor.clearError}
        badge={validBadge}
        labelDraft={labelDraft}
        onLabelChange={setLabelDraft}
        templates={editor.templates}
        onUndo={() => void stepHistory("undo")}
        onRedo={() => void stepHistory("redo")}
        onSaveDraft={() => void handleSaveDraft()}
        onExport={() => void handleExport()}
        onNewWorld={handleNewWorld}
        onOpenTemplate={handleOpenTemplate}
        onOpenFile={(e) => void handleFileChange(e)}
        onReopenDraft={() => void handleReopenDraft()}
        onClose={handleCloseSession}
        onRefresh={() => void editor.refresh()}
      />

      {/* Under the chrome on every view: the hard-error banner, the proposals
          that wait, the results of save and export, and the batch tray. */}
      <Notices
        session={session}
        savedDraft={savedDraft}
        exportOutcome={exportOutcome}
        onOpenPending={(previewId) => void openPending(previewId)}
        onDismissSaved={() => setSavedDraft(null)}
        onDismissExport={() => setExportOutcome(null)}
      />

      {session && editorMode === "edit" && (
        <BatchTray
          operations={batch}
          busy={editor.busy}
          onEdit={(index) => {
            const call = batch[index];
            if (call) openOperation(call.op, call.args ?? {}, null, index);
          }}
          onRemove={(index) => setBatch((queued) => queued.filter((_, i) => i !== index))}
          onClear={() => setBatch([])}
          onPreview={() => void previewBatch()}
        />
      )}

      <ViewTabs
        open={openView}
        onOpen={setOpenView}
        counts={{
          checks: {
            count: allDiagnostics.length,
            tone: errorCount > 0 ? "error" : "warning",
            title: `${allDiagnostics.length} diagnostic${allDiagnostics.length === 1 ? "" : "s"}, ${errorCount} error${errorCount === 1 ? "" : "s"}`,
          },
        }}
      />

      <main className="wb-view-host" data-testid="view-host">
        {openView === "world" && (
          <WorldView
            session={session}
            mode={editorMode}
            catalog={editor.catalog}
            busy={editor.busy}
            analysis={analysis}
            document={worldDocument}
            diagnostics={allDiagnostics}
            selectedNodeId={selectedNodeId}
            target={nav.detailsTarget}
            targetEdges={nav.targetEdges}
            activeSection={activeSection}
            fieldFocus={activeFieldFocus}
            templates={editor.templates}
            onSelectNode={nav.selectInWorld}
            onSelectEdge={graph.selectEdge}
            onSelectSection={nav.selectSection}
            onShowOnGraph={nav.showSelectionOnGraph}
            onPreview={(operations) => void previewOperations(operations)}
            onOpenOperation={openOperation}
            onOpenParty={nav.openParty}
            canOpenParty={nav.canOpenParty}
            onShowDiagnosticOnGraph={nav.showDiagnosticOnGraph}
            onNewWorld={handleNewWorld}
            onOpenTemplate={handleOpenTemplate}
            onOpenFile={(e) => void handleFileChange(e)}
            onOpenDraftView={() => setOpenView("draft")}
          />
        )}
        {openView === "graph" && (
          <GraphView
            model={graph}
            canvasRef={graphRef}
            session={session}
            mode={editorMode}
            catalog={editor.catalog}
            selectedNode={nav.selectedNode}
            focusRequest={nav.focusRequest}
            onFocusHandled={nav.clearFocusRequest}
            onSelectionByHand={nav.clearDiagnosticFocus}
            onNavigate={nav.showNodeOnGraph}
            onOpenFields={nav.openFieldsOfSelection}
            onOpenOperation={openOperation}
            onPreview={(operations) => void previewOperations(operations)}
          />
        )}
        {openView === "kits" && (
          <KitsView
            session={session}
            mode={editorMode}
            catalog={editor.catalog}
            chosen={kitFormNode ? (kitForm?.entry.name ?? null) : null}
            form={kitFormNode}
            onChooseKit={(kit) => openKitForm(kit)}
            onSwitchToEdit={() => setEditorMode("edit")}
          />
        )}
        {openView === "checks" && (
          <ChecksView
            hasWorld={Boolean(session) || analysis !== null || validation !== null}
            diagnostics={allDiagnostics}
            focusedIndex={nav.focusedDiagIndex}
            noTargetFallback={nav.noTargetFallback}
            onOpenParty={nav.openParty}
            canOpenParty={nav.canOpenParty}
            onShowOnGraph={nav.showDiagnosticOnGraph}
          />
        )}
        {openView === "assistant" && <AssistantView session={session} onSlot={setAssistantSlot} />}
        {openView === "draft" && (
          <DraftView
            session={session}
            yamlText={effectiveYaml}
            busy={editor.busy}
            normalization={run.normalization}
            lastRun={lastRun}
            onYamlChange={(text) => {
              // The verdict of the last run is about the text that was sent;
              // once Draft holds another text the badge is "no run"
              // (`renderValidBadge`).
              if (!session) setYamlText(text);
            }}
            onFileChange={(e) => void handleFileChange(e)}
            onOpenText={handleOpenText}
            onValidate={() => void runOp("validate")}
            onNormalize={() => void runOp("normalize")}
            onAnalyze={() => void runOp("analyze")}
            onDownloadNormalized={downloadNormalized}
            onOpenChecks={() => setOpenView("checks")}
            onOpenWorld={() => setOpenView("world")}
            onOpenGraph={() => setOpenView("graph")}
          />
        )}
      </main>

      {/* The assistant of the open draft. It is in the page's tree for as
          long as the draft is open, so its conversation outlasts a look at
          another view; it draws itself into the Assistant view, and draws
          nothing while that view is closed. */}
      {session && (
        <AssistantPanel
          sessionId={session.session_id}
          assistant={session.assistant}
          onProposal={showProposal}
          onChanged={() => void editor.refresh()}
          mount={openView === "assistant" ? assistantSlot : null}
        />
      )}

      {formState && (
        <Modal
          title={
            formState.traySlot === null
              ? "Operation"
              : `Operation ${formState.traySlot + 1} of the batch (${batch.length})`
          }
          testId="operation-form-dialog"
          onDismiss={() => setFormState(null)}
          fill
        >
          <OperationForm
            key={`${formState.entry.name}-${formState.nonce}`}
            entry={formState.entry}
            initialValues={formState.initialValues}
            references={editor.catalog?.helpers.references ?? null}
            suggestedIds={editor.catalog?.helpers.suggested_ids ?? null}
            refusal={formState.refusal}
            reserved={reservedIds}
            busy={editor.busy}
            submitLabel={formState.traySlot === null ? undefined : `Preview batch (${batch.length})`}
            batchLabel={formState.traySlot === null ? undefined : "Update in batch"}
            onSubmit={(call) => {
              const slot = formState.traySlot;
              // A queued operation is previewed with the batch it is part of.
              if (slot === null) void previewFromForm(call, "dialog");
              else void previewBatch(writeTraySlot(slot, call));
            }}
            onAddToBatch={
              editorMode === "edit"
                ? (call) => {
                    const slot = formState.traySlot;
                    if (slot === null) setBatch((queued) => [...queued, call]);
                    else writeTraySlot(slot, call);
                    setFormState(null);
                  }
                : undefined
            }
            onCancel={() => setFormState(null)}
          />
        </Modal>
      )}

      {currentPreview && (
        <PreviewDialog
          preview={currentPreview}
          currentValidation={session?.validation ?? null}
          busy={editor.busy}
          onConfirm={() => void confirmPreview()}
          onCancel={cancelPreview}
          onPreviewAgain={() => void editor.preview(currentPreview.operations)}
          onEditArguments={canEditArguments ? handleEditArguments : undefined}
          onIssueConfirmToken={editor.issueConfirmToken}
          companionOperations={editorMode === "edit" ? catalogNames : undefined}
          onAddCompanion={editorMode === "edit" ? addCompanionToBatch : undefined}
          onAcceptFix={(fix) => void acceptCompanionFix(fix)}
          refusalActions={
            activeDeleteFlow ? (
              <DeleteDialog
                refusal={activeDeleteFlow.refusal}
                operation={activeDeleteFlow.operations[activeDeleteFlow.index] ?? null}
                choices={activeDeleteFlow.offered}
                references={activeDeleteFlow.references}
                catalog={editor.catalog}
                attempt={activeDeleteFlow.attempt}
                unavailable={activeDeleteFlow.unavailable}
                busy={editor.busy}
                onChoose={(onReference, rebindMap) =>
                  void handleDeleteChoice(onReference, rebindMap)
                }
                onCancel={cancelPreview}
              />
            ) : undefined
          }
        />
      )}

      {draftsState && (
        <DraftsDialog
          drafts={draftsState.drafts}
          directory={draftsState.directory}
          busy={editor.busy}
          onOpen={handleChooseDraft}
          onCancel={() => setDraftsState(null)}
        />
      )}

      {dirtyPrompt && session && (
        <DirtyDialog
          label={session.label}
          reason={dirtyPrompt.reason}
          busy={editor.busy}
          onChoose={(choice) => void handleDirtyChoice(choice)}
        />
      )}
    </div>
  );
}
