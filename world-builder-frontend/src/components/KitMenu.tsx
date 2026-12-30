// The kit catalogue (spec 97 §Kits, §Editor UI; ADR-0012 decision 21).
//
// EXTENSION POINT. App.tsx renders this in the left pane whenever a session
// is open. In Inspect it is a read-only catalogue: each kit, the party shape
// it creates and what it authors, so a prepaid issuer, a custodian, a channel
// or a rail is recognisable on the graph. In Edit each kit is also an action:
// it opens the form for that kit; the preview shows the expanded batch.
// Applying a kit is an Edit action, never an Inspect one (criterion 18).
//
// PROPS
//   catalog          `GET /session/{id}/operations`; the kits are `catalog.kits`
//                    (entries with `kit: true`, `shape`, `authors`). Null while
//                    no catalog is loaded.
//   mode             "inspect" | "edit"
//   onOpenOperation  (op, args?) => void. Opens the operation form for `op`
//                    with `args` prefilled; submitting that form previews it.
//
// This first version lists the kits and opens the generic form.

import type { Catalog, EditorMode } from "../lib/editorTypes";

export interface KitMenuProps {
  catalog: Catalog | null;
  mode: EditorMode;
  onOpenOperation: (op: string, args?: Record<string, unknown>) => void;
}

export function KitMenu({ catalog, mode, onOpenOperation }: KitMenuProps) {
  const kits = catalog?.kits ?? [];
  if (kits.length === 0) {
    return (
      <div className="wb-empty" data-testid="kit-menu-empty">
        No kits in the catalog.
      </div>
    );
  }
  return (
    <ul className="wb-kit-menu" data-testid="kit-menu" data-mode={mode}>
      {kits.map((kit) => (
        <li key={kit.name} className="wb-kit" data-testid="kit-item" data-kit={kit.name}>
          <div className="wb-kit-head">
            <span className="wb-kit-name">{kit.shape || kit.name}</span>
            {mode === "edit" && (
              <button
                type="button"
                data-testid="kit-apply"
                data-kit={kit.name}
                title={`Open the form for ${kit.name}; the preview shows the expanded batch`}
                onClick={() => onOpenOperation(kit.name)}
              >
                Apply…
              </button>
            )}
          </div>
          <div className="wb-muted">{kit.name}</div>
          <div className="wb-kit-summary">{kit.authors || kit.summary}</div>
        </li>
      ))}
    </ul>
  );
}
