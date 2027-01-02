// The config structure navigator (spec 74 §Visualization interaction
// minimums, as amended by chapter 104): the sections of the config, on
// World. Selecting a section opens its fields there.
//
// PROPS
//   active          the section that is open, or null
//   onSelect        (section | null) => void
//   counts, totals  nodes and diagnostics per section, and in all
//   entries         optional. The entities of a section that are parties of
//                   their own (calendars, regions, pipeline profiles), listed
//                   under the section so one can be opened without the graph
//   selectedEntryId the entry that is selected (an analysis node id)
//   onSelectEntry   (nodeId) => void

import { SECTIONS } from "../lib/sections";
import type { Section } from "../lib/types";

export interface SectionEntry {
  /** The analysis node id of the entity. */
  id: string;
  label: string;
  kind: string;
}

export interface SectionNavProps {
  active: Section | null;
  onSelect: (section: Section | null) => void;
  /** Counts per section, supplied by the parent (diagnostics & node counts). */
  counts: Partial<Record<Section, { nodes: number; diagnostics: number }>>;
  totals: { nodes: number; diagnostics: number };
  entries?: Partial<Record<Section, SectionEntry[]>>;
  selectedEntryId?: string | null;
  onSelectEntry?: (nodeId: string) => void;
}

export function SectionNav({
  active,
  onSelect,
  counts,
  totals,
  entries = {},
  selectedEntryId = null,
  onSelectEntry,
}: SectionNavProps) {
  return (
    <nav className="wb-section-nav" aria-label="Config sections" data-testid="section-nav">
      <button
        type="button"
        data-testid="section-all"
        data-active={active === null ? "true" : "false"}
        className={`wb-section${active === null ? " wb-section-active" : ""}`}
        onClick={() => onSelect(null)}
      >
        <span className="wb-section-label">All</span>
        <span className="wb-section-counts">
          {totals.nodes} nodes · {totals.diagnostics} diag
        </span>
      </button>
      {SECTIONS.map((s) => {
        const c = counts[s.id] ?? { nodes: 0, diagnostics: 0 };
        const isActive = active === s.id;
        const listed = entries[s.id] ?? [];
        return (
          <div key={s.id} className="wb-section-group">
            <button
              type="button"
              data-testid={`section-${s.id}`}
              data-active={isActive ? "true" : "false"}
              className={`wb-section${isActive ? " wb-section-active" : ""}`}
              onClick={() => onSelect(s.id)}
            >
              <span className="wb-section-label">{s.label}</span>
              <span className="wb-section-counts">
                {c.nodes} nodes · {c.diagnostics} diag
              </span>
            </button>
            {listed.length > 0 && onSelectEntry && (
              <ul className="wb-section-entries" data-testid={`section-entries-${s.id}`}>
                {listed.map((entry) => (
                  <li key={entry.id}>
                    <button
                      type="button"
                      className={`wb-world-item wb-world-item-${entry.kind}${
                        selectedEntryId === entry.id ? " wb-world-item-selected" : ""
                      }`}
                      data-testid="world-item"
                      data-node-id={entry.id}
                      data-kind={entry.kind}
                      data-selected={selectedEntryId === entry.id ? "true" : "false"}
                      onClick={() => onSelectEntry(entry.id)}
                    >
                      {entry.label}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        );
      })}
    </nav>
  );
}
