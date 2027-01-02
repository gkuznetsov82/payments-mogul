// Kits: the kit catalogue and the form of the chosen kit (chapter 104 §Kits;
// spec 97 §Kits, §Editor UI, acceptance criterion 18).
//
// The catalogue lists each kit and the party shape it creates, in both
// modes. Applying a kit is an Edit action: choosing a kit opens its form in
// this view, beside the catalogue, not in a dialog. The form previews as
// every form does; preview and confirm stay the preview dialog of spec 97.
//
// Below 1100 CSS pixels of width the catalogue sits above the form
// (`data-layout="stacked"`).

import { useRef, type ReactNode } from "react";

import { KitMenu } from "../components/KitMenu";
import type { Catalog, EditorMode, SessionState } from "../lib/editorTypes";
import { useViewLayout } from "./useViewLayout";
import { viewPanelId, viewTabId } from "./ViewTabs";

export interface KitsViewProps {
  session: SessionState | null;
  mode: EditorMode;
  catalog: Catalog | null;
  /** The name of the kit whose form is open, or null. */
  chosen: string | null;
  /** The form of the chosen kit (an OperationForm, inline), or null. */
  form: ReactNode;
  onChooseKit: (kit: string) => void;
  onSwitchToEdit: () => void;
}

export function KitsView({ session, mode, catalog, chosen, form, onChooseKit, onSwitchToEdit }: KitsViewProps) {
  const { layout, ref: layoutRef } = useViewLayout();
  const catalogueRef = useRef<HTMLDivElement>(null);

  return (
    <section
      role="tabpanel"
      id={viewPanelId("kits")}
      aria-labelledby={viewTabId("kits")}
      className="wb-view wb-view-kits"
      data-testid="view-kits"
      data-layout={layout}
      data-mode={mode}
      data-form-open={form ? "true" : "false"}
      ref={layoutRef}
    >
      {!session ? (
        <div className="wb-view-empty" data-testid="kits-no-draft">
          <h2>No draft is open</h2>
          <p>
            Kits author party shapes (a custodian, an issuer, a funding rail, a channel, a card
            path, Pop links) into a draft. Open a world to see the kit catalogue.
          </p>
        </div>
      ) : (
        <>
          <div
            className="wb-kits-catalogue wb-slot"
            data-testid="slot-kits"
            ref={catalogueRef}
            tabIndex={-1}
            aria-label="Kit catalogue"
          >
            <h2>Kits</h2>
            <KitMenu catalog={catalog} mode={mode} onOpenOperation={onChooseKit} chosen={chosen} />
          </div>
          <div className="wb-kits-form" data-testid="kit-form" data-kit={chosen ?? ""}>
            <div className="wb-kits-form-bar">
              <button
                type="button"
                className="wb-back-to-list"
                data-testid="back-to-catalogue"
                title="Return to the kit catalogue"
                onClick={() => {
                  const el = catalogueRef.current;
                  if (!el) return;
                  if (typeof el.scrollIntoView === "function") el.scrollIntoView({ block: "start" });
                  el.scrollTop = 0;
                  el.focus({ preventScroll: true });
                }}
              >
                ← Back to catalogue
              </button>
              <h2>{chosen ? `Kit form · ${chosen}` : "Kit form"}</h2>
            </div>
            {form ??
              (mode === "edit" ? (
                <p className="wb-empty" data-testid="kit-form-empty">
                  Choose Apply on a kit: its form opens here. Nothing changes until you confirm
                  the preview.
                </p>
              ) : (
                <p className="wb-empty" data-testid="kit-form-inspect">
                  Applying a kit is an Edit action.{" "}
                  <button
                    type="button"
                    className="wb-link-btn"
                    data-testid="kits-switch-to-edit"
                    onClick={onSwitchToEdit}
                  >
                    Switch to Edit
                  </button>{" "}
                  to open a kit's form here.
                </p>
              ))}
          </div>
        </>
      )}
    </section>
  );
}
