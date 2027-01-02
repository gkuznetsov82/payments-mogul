// The operation catalog as a menu (spec 97 §Operation catalog, §Editor UI).
//
// Lists every operation of `GET /session/{id}/operations`, grouped by the
// catalog's groups in the catalog's order, with a text filter over the name
// and the summary. Choosing one calls `onOpenOperation(name)`, which opens
// the form for it; submitting that form previews the operation. This is the
// generic path that makes every operation reachable; entity forms, graph
// actions and the kit menu are shortcuts to the same forms. World shows it
// under its list in Edit (views/WorldView.tsx, chapter 104).
//
// PROPS
//   catalog          the catalog, or null while none is loaded
//   onOpenOperation  (op, args?) => void
//   includeKits      also list the kits (default false: the kit menu has them)

import { useMemo, useState } from "react";

import type { Catalog, CatalogEntry } from "../lib/editorTypes";
import { groupLabel } from "../lib/editorFormat";

export interface OperationsMenuProps {
  catalog: Catalog | null;
  onOpenOperation: (op: string, args?: Record<string, unknown>) => void;
  includeKits?: boolean;
}

export function OperationsMenu({
  catalog,
  onOpenOperation,
  includeKits = false,
}: OperationsMenuProps) {
  const [filter, setFilter] = useState("");
  const [openGroups, setOpenGroups] = useState<Set<string>>(new Set());

  const entries: CatalogEntry[] = useMemo(() => {
    if (!catalog) return [];
    return includeKits ? [...catalog.operations, ...catalog.kits] : catalog.operations;
  }, [catalog, includeKits]);

  const needle = filter.trim().toLowerCase();
  const grouped = useMemo(() => {
    const matches = entries.filter(
      (e) =>
        needle === "" ||
        e.name.toLowerCase().includes(needle) ||
        e.summary.toLowerCase().includes(needle),
    );
    const order = catalog?.groups ?? [];
    const byGroup = new Map<string, CatalogEntry[]>();
    for (const e of matches) {
      const list = byGroup.get(e.group) ?? [];
      list.push(e);
      byGroup.set(e.group, list);
    }
    const groups = [
      ...order.filter((g) => byGroup.has(g)),
      ...[...byGroup.keys()].filter((g) => !order.includes(g)),
    ];
    return groups.map((g) => ({ group: g, entries: byGroup.get(g)! }));
  }, [entries, needle, catalog]);

  function toggleGroup(group: string) {
    setOpenGroups((prev) => {
      const next = new Set(prev);
      if (next.has(group)) next.delete(group);
      else next.add(group);
      return next;
    });
  }

  if (!catalog) {
    return (
      <div className="wb-empty" data-testid="operations-menu-empty">
        Open or create a world to see its operations.
      </div>
    );
  }

  const matchCount = grouped.reduce((n, g) => n + g.entries.length, 0);

  return (
    <div className="wb-opmenu" data-testid="operations-menu" data-count={matchCount}>
      <input
        type="search"
        className="wb-opmenu-filter"
        placeholder="Filter operations…"
        aria-label="Filter operations"
        data-testid="operations-filter"
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
      />
      {matchCount === 0 && (
        <div className="wb-empty" data-testid="operations-none">
          No operation matches.
        </div>
      )}
      {grouped.map(({ group, entries: items }) => {
        // A filter shows its matches; without one a group opens on click.
        const open = needle !== "" || openGroups.has(group);
        return (
          <div key={group} className="wb-opmenu-group" data-testid="operations-group" data-group={group}>
            <button
              type="button"
              className="wb-opmenu-group-head"
              data-testid={`operations-group-${group}`}
              aria-expanded={open}
              onClick={() => toggleGroup(group)}
            >
              <span>
                {open ? "▾" : "▸"} {groupLabel(group)}
              </span>
              <span className="wb-section-counts">{items.length}</span>
            </button>
            {open && (
              <ul className="wb-opmenu-list">
                {items.map((e) => (
                  <li key={e.name}>
                    <button
                      type="button"
                      className="wb-opmenu-item"
                      data-testid="operation-item"
                      data-op={e.name}
                      title={e.summary}
                      onClick={() => onOpenOperation(e.name)}
                    >
                      <span className="wb-opmenu-name">{e.name}</span>
                      <span className="wb-opmenu-summary">{e.summary}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        );
      })}
    </div>
  );
}
