// The labeled fields of a config section (chapter 104 §World: "It also lists
// the config sections chapter 74 names, so a section can be opened without
// the graph").
//
// A section is not a node of the analysis graph, so the inspect route has
// nothing to answer for it. The page builds the same shape itself from the
// parsed draft document the session carries (`session.document.parsed`): one
// labeled field per key of the section. It holds no schema of a section.
// What can be edited is read from the operation catalog: the catalog groups
// the operations that write a section under `document`, and names each
// `set_<section>`. A key of the section that is an argument of that
// operation is an input in Edit; every other key is shown as authored, and
// the operation's own form is one press away. A section whose value is a
// list (calendars, regions) or that holds the parties (world, pipeline) is
// shown through its entries, which are parties of their own.

import { humanize, inferType, isPlainObject } from "../components/EntityFields";
import type { Catalog, InspectField, InspectPayload } from "../lib/editorTypes";
import { SECTIONS } from "../lib/sections";
import type { Section } from "../lib/types";

/** The group of the catalog whose operations write the document's sections. */
const SECTION_GROUP = "document";

/** The node id the page gives a section, so a diagnostic can name a field of it. */
export function sectionNodeId(section: Section): string {
  return `section:${section}`;
}

export function sectionLabel(section: Section): string {
  return SECTIONS.find((s) => s.id === section)?.label ?? humanize(section);
}

/** The section a document path starts in (`simulation.agent_method_order`). */
export function sectionOfPath(path: string | null | undefined): Section | null {
  if (!path) return null;
  const head = path.split(".", 1)[0].split("[", 1)[0];
  return SECTIONS.some((s) => s.id === head) ? (head as Section) : null;
}

/** The operation of the catalog that writes a section, when it has one. */
function sectionOperation(catalog: Catalog | null | undefined, section: Section) {
  return (
    catalog?.operations.find((e) => e.group === SECTION_GROUP && e.name === `set_${section}`) ?? null
  );
}

/**
 * The fields of a section as the entity pane shows them, or null when the
 * document has no such section (or holds it as something that is not a
 * mapping of keys).
 */
export function sectionPayload(
  section: Section,
  document: Record<string, unknown> | null | undefined,
  catalog: Catalog | null | undefined,
): InspectPayload | null {
  const value = document?.[section];
  if (!isPlainObject(value)) return null;
  const entry = sectionOperation(catalog, section);
  const declared = entry?.arguments.properties ?? {};
  const fields: InspectField[] = Object.entries(value)
    // The entities of a section are listed as parties, not as one field.
    .filter(([, item]) => !(Array.isArray(item) && item.some((row) => isPlainObject(row))))
    .map(([key, item]) => ({
      key,
      label: humanize(key),
      value: item,
      type: inferType(item),
      options: null,
      path: `${section}.${key}`,
      edit:
        entry && key in declared && !isPlainObject(item)
          ? { op: entry.name, arg: key, args: {} }
          : null,
      help: null,
    }));
  return {
    node_id: sectionNodeId(section),
    kind: "config_section",
    id: section,
    title: sectionLabel(section),
    shape: null,
    sections: [{ title: "Fields", fields, rows: null }],
    actions: entry
      ? [{ label: `Open the ${entry.name} form…`, op: entry.name, args: {}, kind: "update" }]
      : [],
    raw: value,
  };
}
