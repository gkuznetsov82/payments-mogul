// The chrome of the page (chapter 104 §Chrome): one bar above the views.
//
// Always in view: the draft name, the validity badge, whether the draft is
// saved, Undo, Save draft and Export. A menu on the bar holds New world,
// Open a template, Open YAML, Reopen draft, Close, Redo and the Inspect /
// Edit switch. The menu is a disclosure: its items are in the document only
// while it is open, and it closes when an item is chosen, on Escape and on a
// press outside it.
//
// The bar shows what the service answered and derives nothing: the badge is
// built by App.tsx from the session's validation report (or from the last
// viewer run), the depths and labels of undo and redo are the session's.
//
// PROPS
//   session        the open session state, or null
//   mode           "inspect" | "edit"; `onModeChange` switches it
//   busy           a request of the editor is running: the actions wait
//   status         one word on what the page is doing ("running…", "idle")
//   serverError    the failure of the last viewer run, when there is one
//   editorError    the last failure of the editor that is not a preview
//                  refusal; `onDismissEditorError` clears it
//   badge          the validity badge (`valid-badge`)
//   labelDraft     the text of the draft-name field; Save draft writes it
//   templates      the templates the service offers
//   on…            the actions; each only asks App.tsx, which owns the flows

import {
  useEffect,
  useId,
  useRef,
  useState,
  type ChangeEvent,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from "react";

import type { EditorMode, SessionState } from "../lib/editorTypes";
import "./chrome.css";

export interface ChromeProps {
  session: SessionState | null;
  mode: EditorMode;
  onModeChange: (mode: EditorMode) => void;
  busy: boolean;
  status: string;
  serverError: string | null;
  editorError: string | null;
  onDismissEditorError: () => void;
  badge: ReactNode;
  labelDraft: string;
  onLabelChange: (label: string) => void;
  templates: string[];
  onUndo: () => void;
  onRedo: () => void;
  onSaveDraft: () => void;
  onExport: () => void;
  onNewWorld: () => void;
  onOpenTemplate: (template: string) => void;
  /** A YAML file was chosen: open it as a draft. */
  onOpenFile: (e: ChangeEvent<HTMLInputElement>) => void;
  onReopenDraft: () => void;
  onClose: () => void;
  onRefresh: () => void;
}

export function Chrome(props: ChromeProps) {
  const { session, mode, busy } = props;
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const itemsId = useId();

  // A press outside the menu closes it; Escape closes it and gives the focus
  // back to its button.
  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (e: Event) => {
      if (menuRef.current && e.target instanceof Node && !menuRef.current.contains(e.target)) {
        setMenuOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setMenuOpen(false);
      buttonRef.current?.focus();
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);

  /** Run an item of the menu; the menu closes. */
  const choose = (action: () => void) => () => {
    setMenuOpen(false);
    action();
  };

  // A press on the frame of the menu (not on one of its controls) opens and
  // closes it like its button does.
  const onFrameClick = (e: ReactMouseEvent<HTMLDivElement>) => {
    if (e.target === e.currentTarget) setMenuOpen((open) => !open);
  };

  return (
    <header className="wb-chrome" data-testid="chrome" data-mode={mode}>
      <h1 className="wb-chrome-title">
        WORLD BUILDER <span className="wb-chrome-level">· v0.5_editor</span>
      </h1>

      {/* The draft name. The field is as wide as the name it holds (the
          hidden copy of the name beside it gives the width) while the bar
          has the room, and gives way before the bar takes a second line;
          the title carries the whole name in any case. */}
      {session && (
        <span className="wb-session-name" data-testid="session-name" data-name={props.labelDraft}>
          <input
            type="text"
            className="wb-session-label"
            data-testid="session-label"
            aria-label="Draft label"
            title={`${props.labelDraft}\nThe name of the draft. Save draft writes it.`}
            size={1}
            value={props.labelDraft}
            onChange={(e) => props.onLabelChange(e.target.value)}
          />
        </span>
      )}

      {session ? (
        <span
          className="wb-session-status"
          data-testid="session-status"
          data-session-id={session.session_id}
        >
          <span
            className={session.dirty ? "wb-dirty" : "wb-clean"}
            data-testid="session-dirty"
            data-dirty={session.dirty ? "true" : "false"}
          >
            {session.dirty ? "● unsaved changes" : "saved"}
          </span>
          <span className="wb-chrome-fine" data-testid="session-revision">
            rev {session.revision}
          </span>
          <span className="wb-chrome-fine" data-testid="session-undo-depth">
            undo {session.undo_depth}
          </span>
          <button
            type="button"
            className="wb-link-btn"
            data-testid="btn-refresh-session"
            title="Read the draft again (after the assistant or an MCP host changed it)"
            onClick={props.onRefresh}
          >
            refresh
          </button>
        </span>
      ) : (
        <span className="wb-session-status wb-muted" data-testid="session-none">
          no draft open
        </span>
      )}

      {props.badge}

      <span className="wb-meta wb-chrome-status" data-testid="chrome-status">
        {props.status}
        {props.serverError && (
          <span className="wb-error" data-testid="server-error">
            {" "}
            · {props.serverError}
          </span>
        )}
        {props.editorError && (
          <span className="wb-error" data-testid="editor-error">
            {" "}
            · {props.editorError}{" "}
            <button
              type="button"
              className="wb-link-btn"
              data-testid="editor-error-dismiss"
              onClick={props.onDismissEditorError}
            >
              dismiss
            </button>
          </span>
        )}
      </span>

      <span className="wb-chrome-actions">
        <button
          type="button"
          data-testid="btn-undo"
          disabled={!session || session.undo_depth === 0 || busy}
          title={session?.undo_label ? `Undo: ${session.undo_label}` : "Nothing to undo"}
          onClick={props.onUndo}
        >
          Undo
        </button>
        <button
          type="button"
          data-testid="btn-save-draft"
          title="Write the draft, valid or not, to the local drafts directory"
          disabled={!session || busy}
          onClick={props.onSaveDraft}
        >
          Save draft
        </button>
        <button
          type="button"
          data-testid="btn-export"
          title="Download the normalized YAML. Refused while the draft has hard errors."
          disabled={!session || busy}
          onClick={props.onExport}
        >
          Export
        </button>

        <span
          className={`wb-chrome-mode wb-chrome-mode-${mode}`}
          data-testid="mode-indicator"
          data-mode={mode}
          title="The mode of the page. The menu switches it."
        >
          {mode === "edit" ? "Edit" : "Inspect"}
        </span>

        <div
          className="wb-chrome-menu"
          ref={menuRef}
          data-testid="chrome-menu"
          data-open={menuOpen ? "true" : "false"}
          onClick={onFrameClick}
        >
          <button
            type="button"
            ref={buttonRef}
            className="wb-chrome-menu-button"
            data-testid="chrome-menu-button"
            aria-haspopup="true"
            aria-expanded={menuOpen}
            aria-controls={menuOpen ? itemsId : undefined}
            onClick={() => setMenuOpen((open) => !open)}
          >
            Menu ▾
          </button>
          {menuOpen && (
            <div
              className="wb-chrome-menu-items"
              id={itemsId}
              role="group"
              aria-label="Draft menu"
              data-testid="chrome-menu-items"
            >
              <button
                type="button"
                data-testid="btn-new-world"
                disabled={busy}
                onClick={choose(props.onNewWorld)}
              >
                New world
              </button>
              <label className="wb-chrome-menu-row">
                <span>Open a template</span>
                <select
                  data-testid="select-template"
                  aria-label="Open a template"
                  value=""
                  disabled={busy}
                  onChange={(e) => {
                    const template = e.target.value;
                    if (!template) return;
                    setMenuOpen(false);
                    props.onOpenTemplate(template);
                  }}
                >
                  <option value="">template…</option>
                  {props.templates.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </select>
              </label>
              <label className="wb-chrome-menu-row" data-testid="menu-open-yaml">
                <span>Open YAML</span>
                <input
                  type="file"
                  accept=".yaml,.yml"
                  aria-label="Open a YAML file as a draft"
                  data-testid="menu-file-input"
                  disabled={busy}
                  onChange={(e) => {
                    setMenuOpen(false);
                    props.onOpenFile(e);
                  }}
                />
              </label>
              <button
                type="button"
                data-testid="btn-reopen-draft"
                disabled={busy}
                onClick={choose(props.onReopenDraft)}
              >
                Reopen draft
              </button>
              <button
                type="button"
                data-testid="btn-close-session"
                disabled={!session || busy}
                onClick={choose(props.onClose)}
              >
                Close
              </button>
              <button
                type="button"
                data-testid="btn-redo"
                disabled={!session || session.redo_depth === 0 || busy}
                title={session?.redo_label ? `Redo: ${session.redo_label}` : "Nothing to redo"}
                onClick={choose(props.onRedo)}
              >
                Redo
              </button>
              <span
                className="wb-mode-switch"
                role="group"
                aria-label="Mode"
                data-testid="mode-switch"
                data-mode={mode}
              >
                <button
                  type="button"
                  data-testid="mode-inspect"
                  data-active={mode === "inspect" ? "true" : "false"}
                  aria-pressed={mode === "inspect"}
                  className={mode === "inspect" ? "wb-btn-active" : ""}
                  onClick={choose(() => props.onModeChange("inspect"))}
                >
                  Inspect
                </button>
                <button
                  type="button"
                  data-testid="mode-edit"
                  data-active={mode === "edit" ? "true" : "false"}
                  aria-pressed={mode === "edit"}
                  className={mode === "edit" ? "wb-btn-active" : ""}
                  onClick={choose(() => props.onModeChange("edit"))}
                >
                  Edit
                </button>
              </span>
            </div>
          )}
        </div>
      </span>
    </header>
  );
}
