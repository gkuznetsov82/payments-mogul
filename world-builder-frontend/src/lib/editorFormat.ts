// Small presentation helpers shared by the editor components. Nothing here
// knows the config schema: values are shown as the service returned them.

import type { CompanionFix, PreviewBody } from "./editorTypes";

/** How many editor findings of each kind a preview carries (spec 97
 *  §Fitting kits to existing routes, §Companion fixes). `companion_fixes[]`
 *  holds two kinds: a fix repairs a loader code, an offer is an optional
 *  change, so the two are counted apart. */
export interface PreviewFindingCounts {
  routeMismatches: number;
  /** Entries of `companion_fixes[]` that repair a code. */
  fixes: number;
  /** Entries of `companion_fixes[]` of kind `offer`: optional changes. */
  offers: number;
  /** Fixes the preview does not offer (`withheld_fixes[]`). */
  withheld: number;
}

export function previewFindingCounts(
  body: Pick<PreviewBody, "route_mismatches" | "companion_fixes" | "withheld_fixes">,
): PreviewFindingCounts {
  const entries = body.companion_fixes ?? [];
  const offers = entries.filter((entry) => entry.kind === "offer").length;
  return {
    routeMismatches: (body.route_mismatches ?? []).length,
    fixes: entries.length - offers,
    offers,
    withheld: (body.withheld_fixes ?? []).length,
  };
}

/** An entry of `companion_fixes[]` named inside a sentence: "the fix for
 *  E_..." for a repair, "the optional change" for an offer (which repairs no
 *  code, so it has none to be named by). */
export function companionEntryName(entry: CompanionFix): string {
  return entry.kind === "offer" ? "the optional change" : `the fix for ${entry.code}`;
}

/** A value of a diff row, a money fact or a refusal detail, as one line of text. */
export function formatValue(value: unknown): string {
  if (value === undefined || value === null) return "—";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

/** True when a value is better shown as an indented block than inline. */
export function isStructured(value: unknown): boolean {
  return typeof value === "object" && value !== null;
}

export function formatBlock(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

const GROUP_LABELS: Record<string, string> = {
  document: "Document and scenario",
  calendars_regions: "Calendars and regions",
  vendors_products: "Vendors and products",
  pops: "Pops",
  pipeline: "Pipeline profiles",
  pricing: "Pricing",
  rename: "Rename",
  kits: "Kits",
};

/** Display name of a catalog group (spec 97 §Operation catalog headings). */
export function groupLabel(group: string): string {
  return GROUP_LABELS[group] ?? group;
}

const MAX_KNOWN_VALUES = 200;

/**
 * Every string the parsed document holds, by the key it is
 * authored under. Operation arguments are named after the chapter 40 fields,
 * so this offers the ids and refs already in the draft as suggestions for an
 * argument of the same name (`vendor_id`, `product_id`, `ledger_ref`, ...).
 * It is a typing aid only: nothing is checked against it, and the form does
 * not learn the schema from it.
 */
export function knownValuesByKey(doc: unknown): Record<string, string[]> {
  const sets = new Map<string, Set<string>>();
  const visit = (node: unknown) => {
    if (Array.isArray(node)) {
      for (const item of node) visit(item);
      return;
    }
    if (node === null || typeof node !== "object") return;
    for (const [key, value] of Object.entries(node as Record<string, unknown>)) {
      if (typeof value === "string" && value.length > 0 && value.length <= 120) {
        let set = sets.get(key);
        if (!set) {
          set = new Set<string>();
          sets.set(key, set);
        }
        if (set.size < MAX_KNOWN_VALUES) set.add(value);
      } else {
        visit(value);
      }
    }
  };
  visit(doc);
  const out: Record<string, string[]> = {};
  for (const [key, set] of sets) out[key] = [...set].sort();
  return out;
}

/** Hand a text to the browser as a file download. Returns false when the
 *  environment cannot (no object URLs). */
export function downloadText(filename: string, text: string, mime = "text/yaml"): boolean {
  if (typeof URL === "undefined" || typeof URL.createObjectURL !== "function") return false;
  const blob = new Blob([text], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  if (typeof URL.revokeObjectURL === "function") URL.revokeObjectURL(url);
  return true;
}

/** A file name for an exported or downloaded world, from the session label. */
export function exportFileName(label: string | null | undefined): string {
  const stem = (label ?? "")
    .trim()
    .replace(/\.(ya?ml)$/i, "")
    .replace(/[^A-Za-z0-9._-]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return `${stem || "world-config"}.yaml`;
}
