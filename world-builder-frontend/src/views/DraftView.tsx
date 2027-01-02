// Draft: the YAML of the draft, and the viewer's actions on it (chapter 104
// §Draft; spec 74 `v0_viewer`).
//
// While a session is open the text is the session's and changes through
// operations only. With no session the author pastes YAML or loads a file
// here. Validate, Normalize and Analyze send the text that is shown, and the
// normalized preview is on this view. After Analyze with no session, the
// world the service answered is what World, Graph and Checks show.

import type { ChangeEvent } from "react";

import type { SessionState } from "../lib/editorTypes";
import type { NormalizationReport } from "../lib/types";
import { viewPanelId, viewTabId } from "./ViewTabs";

export interface DraftRunSummary {
  /** What ran last: validate, normalize or analyze. */
  mode: string;
  valid: boolean | null;
  nodes: number;
  diagnostics: number;
}

export interface DraftViewProps {
  session: SessionState | null;
  /** The text shown: the session's document, or what the author typed. */
  yamlText: string;
  busy: boolean;
  normalization: NormalizationReport | null;
  /** What the last viewer run answered, while it is about the text shown. */
  lastRun: DraftRunSummary | null;
  onYamlChange: (text: string) => void;
  onFileChange: (e: ChangeEvent<HTMLInputElement>) => void;
  onOpenText: () => void;
  onValidate: () => void;
  onNormalize: () => void;
  onAnalyze: () => void;
  onDownloadNormalized: () => void;
  onOpenChecks: () => void;
  onOpenWorld: () => void;
  onOpenGraph: () => void;
}

export function DraftView(props: DraftViewProps) {
  const { session, normalization, lastRun } = props;
  const normalized = normalization?.normalized_yaml ?? null;
  return (
    <section
      role="tabpanel"
      id={viewPanelId("draft")}
      aria-labelledby={viewTabId("draft")}
      className="wb-view wb-view-draft"
      data-testid="view-draft"
      data-normalized={normalized ? "true" : "false"}
    >
      <div className="wb-toolbar wb-draft-toolbar" data-testid="draft-toolbar">
        <label className="wb-inline-label">
          <span>Load YAML</span>
          <input
            type="file"
            accept=".yaml,.yml"
            aria-label="Load YAML file"
            data-testid="file-input"
            onChange={props.onFileChange}
          />
        </label>
        <button
          type="button"
          data-testid="btn-open-text"
          title="Open the YAML text below as a draft"
          disabled={Boolean(session) || !props.yamlText.trim() || props.busy}
          onClick={props.onOpenText}
        >
          Edit YAML text
        </button>
        <span className="wb-toolbar-sep" />
        <button type="button" data-testid="btn-validate" onClick={props.onValidate}>
          Validate
        </button>
        <button type="button" data-testid="btn-normalize" onClick={props.onNormalize}>
          Normalize
        </button>
        <button type="button" data-testid="btn-analyze" onClick={props.onAnalyze}>
          Analyze
        </button>
        <button
          type="button"
          data-testid="btn-download"
          disabled={!normalized}
          onClick={props.onDownloadNormalized}
        >
          Download normalized
        </button>
      </div>

      {lastRun && (
        <p
          className="wb-notice wb-draft-run"
          role="status"
          data-testid="draft-run-summary"
          data-mode={lastRun.mode}
        >
          Last run: {lastRun.mode}.{" "}
          {lastRun.valid === null ? "" : lastRun.valid ? "The text is valid. " : "The text has hard errors. "}
          {lastRun.nodes} node{lastRun.nodes === 1 ? "" : "s"}, {lastRun.diagnostics} diagnostic
          {lastRun.diagnostics === 1 ? "" : "s"}.{" "}
          <button type="button" className="wb-link-btn" data-testid="draft-open-checks" onClick={props.onOpenChecks}>
            Checks
          </button>{" "}
          ·{" "}
          <button type="button" className="wb-link-btn" data-testid="draft-open-world" onClick={props.onOpenWorld}>
            World
          </button>{" "}
          ·{" "}
          <button type="button" className="wb-link-btn" data-testid="draft-open-graph" onClick={props.onOpenGraph}>
            Graph
          </button>
        </p>
      )}

      <div className="wb-draft-body">
        <div className="wb-pane wb-draft-yaml">
          <h2>{session ? "Draft YAML" : "YAML input"}</h2>
          {session && (
            <p className="wb-muted" data-testid="yaml-readonly-hint">
              The draft's YAML. It changes through operations; close the draft to edit the text
              by hand.
            </p>
          )}
          <textarea
            data-testid="yaml-input"
            aria-label={session ? "Draft YAML" : "YAML input"}
            spellCheck={false}
            value={props.yamlText}
            readOnly={Boolean(session)}
            onChange={(e) => props.onYamlChange(e.target.value)}
            placeholder="Paste YAML here, or load a file…"
          />
        </div>
        {normalized && (
          <div className="wb-pane wb-draft-normalized">
            <h2>Normalized YAML</h2>
            <pre data-testid="normalized-preview" className="wb-normalized">
              {normalized}
            </pre>
          </div>
        )}
      </div>
    </section>
  );
}
