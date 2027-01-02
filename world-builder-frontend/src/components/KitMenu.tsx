// The kit catalogue (spec 97 §Kits, §Editor UI; chapter 104 §Kits; ADR-0012
// decisions 21 and 39; acceptance criterion 18).
//
// The Kits view renders this beside the form of the chosen kit. In BOTH
// modes it lists every kit of the catalog: the party shape the kit creates,
// the kit's name and what it authors, so a prepaid issuer, a custodian, a
// channel or a rail is recognisable (World names the same shape on the
// selected entity). In Inspect that is all it is: a catalogue, with no apply
// control. In Edit each kit is also an action: Apply opens the form for that
// kit in the same view (components/OperationForm.tsx, generated from the
// kit's argument schema); the preview shows the expanded batch.
//
// The catalogue is read from the catalog alone. No kit is named here: a kit
// the service adds appears without a UI change.
//
// PROPS
//   catalog          `GET /session/{id}/operations`; the kits are `catalog.kits`
//                    (entries with `kit: true`, `shape`, `authors`). Null while
//                    no catalog is loaded.
//   mode             "inspect" | "edit"
//   onOpenOperation  (op, args?) => void. Opens the operation form for `op`;
//                    submitting that form previews it.
//   chosen           optional. The name of the kit whose form is open: its
//                    entry is marked.

import { moneyFactsOf } from "../lib/catalogSchema";
import type { ArgumentSchema, Catalog, CatalogEntry, EditorMode } from "../lib/editorTypes";
import "./kitMenu.css";

export interface KitMenuProps {
  catalog: Catalog | null;
  mode: EditorMode;
  onOpenOperation: (op: string, args?: Record<string, unknown>) => void;
  chosen?: string | null;
}

interface KitArgument {
  name: string;
  required: boolean;
  description: string | null;
}

/** The arguments a kit takes, the required ones first, as the catalog declares them. */
function kitArguments(kit: CatalogEntry): KitArgument[] {
  const properties: Record<string, ArgumentSchema> = kit.arguments?.properties ?? {};
  const required = new Set(kit.arguments?.required ?? []);
  const all = Object.entries(properties).map(([name, schema]) => ({
    name,
    required: required.has(name),
    description: typeof schema?.description === "string" ? schema.description : null,
  }));
  return [...all.filter((a) => a.required), ...all.filter((a) => !a.required)];
}

/** The longer text of a kit, folded away so the catalogue stays a list: what
 *  the kit does, the arguments it asks for, the money facts it always
 *  requires (at any depth of its arguments), what must exist beside it and
 *  the validation codes it is written to satisfy. */
function KitNeeds({ kit }: { kit: CatalogEntry }) {
  const args = kitArguments(kit);
  const companions = kit.required_companions ?? [];
  const codes = kit.validation_codes ?? [];
  const summary = kit.summary && kit.summary !== kit.authors ? kit.summary : "";
  const facts = moneyFactsOf(kit.arguments?.properties ?? {}).filter((f) => f.required === "always");
  if (!summary && args.length === 0 && companions.length === 0 && codes.length === 0) return null;
  const requiredCount = args.filter((a) => a.required).length;
  return (
    <details className="wb-kit-needs" data-testid="kit-needs">
      <summary>
        What it does and asks for
        {args.length > 0 && (
          <span className="wb-muted">
            {" "}
            ({requiredCount} required of {args.length})
          </span>
        )}
      </summary>
      {summary && (
        <p className="wb-kit-line wb-kit-text" data-testid="kit-summary">
          {summary}
        </p>
      )}
      {args.length > 0 && (
        <ul className="wb-kit-args">
          {args.map((arg) => (
            <li key={arg.name} data-testid="kit-argument" data-required={arg.required ? "true" : "false"}>
              <code>{arg.name}</code>
              {arg.required && (
                <span className="wb-kit-required" title="Required">
                  *
                </span>
              )}
              {arg.description && <span className="wb-muted"> {arg.description}</span>}
            </li>
          ))}
        </ul>
      )}
      {facts.length > 0 && (
        <div className="wb-kit-line" data-testid="kit-money-facts">
          <span className="wb-muted">Money facts it always requires:</span>
          <ul className="wb-kit-args">
            {facts.map((fact) => (
              <li key={fact.path} data-testid="kit-money-fact" data-path={fact.path}>
                <code>{fact.path}</code> <span className="wb-muted">{fact.amount}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {companions.length > 0 && (
        <div className="wb-kit-line" data-testid="kit-companions">
          <span className="wb-muted">Needs with it:</span>
          <ul className="wb-kit-args">
            {companions.map((companion, idx) => (
              <li key={idx}>{companion}</li>
            ))}
          </ul>
        </div>
      )}
      {codes.length > 0 && (
        <p className="wb-kit-line" data-testid="kit-codes">
          <span className="wb-muted">Written to satisfy:</span> {codes.join(", ")}
        </p>
      )}
    </details>
  );
}

export function KitMenu({ catalog, mode, onOpenOperation, chosen = null }: KitMenuProps) {
  const kits = catalog?.kits ?? [];
  if (kits.length === 0) {
    return (
      <div className="wb-empty" data-testid="kit-menu-empty">
        No kits in the catalog.
      </div>
    );
  }
  return (
    <div className="wb-kit-catalogue" data-testid="kit-catalogue" data-mode={mode}>
      <p className="wb-kit-hint" data-testid="kit-hint">
        {mode === "edit"
          ? "Each kit authors one party shape as a single previewed batch."
          : "The party shapes kits create. Switch to Edit to apply a kit."}
      </p>
      <ul className="wb-kit-menu" data-testid="kit-menu" data-mode={mode}>
        {kits.map((kit) => (
          <li
            key={kit.name}
            className={`wb-kit${chosen === kit.name ? " wb-kit-chosen" : ""}`}
            data-testid="kit-item"
            data-kit={kit.name}
            data-chosen={chosen === kit.name ? "true" : "false"}
          >
            <div className="wb-kit-head">
              <span className="wb-kit-name" data-testid="kit-shape">
                {kit.shape || kit.name}
              </span>
              {mode === "edit" && (
                <button
                  type="button"
                  data-testid="kit-apply"
                  data-kit={kit.name}
                  aria-pressed={chosen === kit.name}
                  title={`Open the form for ${kit.name}; the preview shows the expanded batch`}
                  onClick={() => onOpenOperation(kit.name)}
                >
                  Apply…
                </button>
              )}
            </div>
            <code className="wb-kit-id" data-testid="kit-name">
              {kit.name}
            </code>
            {kit.authors && (
              <div className="wb-kit-summary" data-testid="kit-authors">
                <span className="wb-kit-label">Authors</span> {kit.authors}
              </div>
            )}
            <KitNeeds kit={kit} />
          </li>
        ))}
      </ul>
    </div>
  );
}
