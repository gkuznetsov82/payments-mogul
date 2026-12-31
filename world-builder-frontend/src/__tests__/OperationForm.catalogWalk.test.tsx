/* The whole catalog through the form generator (spec 97 §Editor UI, ADR-0012
 * decision 26): every operation and every kit of the running service gets a
 * form with a control at every depth. A raw JSON input is left for the one
 * value whose shape chapter 40 leaves open (`fees[].filter`), and for
 * nothing else.
 */

import { cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { OperationForm } from "../components/OperationForm";
import { controlOf } from "../lib/catalogSchema";
import type { ArgumentSchema, CatalogEntry } from "../lib/editorTypes";
import { allEntries, capturedReferences, jsonInputs, openEverything } from "./formHarness";

afterEach(cleanup);

/** The arguments a form edits as raw JSON: chapter 40 leaves their shape open. */
const OPEN_SHAPES = ["add_fee:filter", "update_fee:filter"];

interface Node {
  operation: string;
  path: string;
  schema: ArgumentSchema;
  part: "argument" | "item" | "value" | "key";
}

function walk(operation: string, path: string, schema: ArgumentSchema, part: Node["part"], out: Node[]) {
  out.push({ operation, path, schema, part });
  for (const [key, sub] of Object.entries(schema.properties ?? {})) {
    walk(operation, `${path}.${key}`, sub, "argument", out);
  }
  if (schema.items) walk(operation, `${path}[]`, schema.items, "item", out);
  if (schema.additionalProperties && typeof schema.additionalProperties === "object") {
    walk(operation, `${path}.*`, schema.additionalProperties, "value", out);
  }
  if (schema.propertyNames) walk(operation, `${path}(key)`, schema.propertyNames, "key", out);
}

function nodesOf(entry: CatalogEntry): Node[] {
  const out: Node[] = [];
  for (const [name, schema] of Object.entries(entry.arguments.properties)) {
    walk(entry.name, name, schema, "argument", out);
  }
  return out;
}

const ENTRIES = allEntries();

describe("the captured catalog", () => {
  it("holds every operation and kit, with the entries the pickers read", () => {
    expect(ENTRIES.length).toBeGreaterThan(100);
    expect(ENTRIES.filter((e) => e.kit).length).toBeGreaterThanOrEqual(9);
    const references = capturedReferences();
    for (const kind of ["vendor", "product", "pop", "profile", "role", "intent", "fee", "demand", "container", "ledger"]) {
      expect(references[kind]?.length, kind).toBeGreaterThan(0);
    }
    expect(references.context_role.map((e) => e.id)).toContain("ctx.instrument");
  });

  it("gives every schema, at every depth, a control; raw JSON only for fees[].filter", () => {
    const without: string[] = [];
    const json: string[] = [];
    for (const entry of ENTRIES) {
      for (const node of nodesOf(entry)) {
        const kind = controlOf(node.schema);
        if (kind === "?") without.push(`${node.operation}:${node.path}`);
        if (kind === "json") json.push(`${node.operation}:${node.path}`);
        // The key of a map is typed or picked: a string.
        if (node.part === "key") expect(node.schema.type, `${node.operation}:${node.path}`).toBe("string");
      }
    }
    expect(without).toEqual([]);
    expect(json.sort()).toEqual(OPEN_SHAPES);
  });
});

describe("every form of the catalog, opened in full", () => {
  it.each(ENTRIES.map((entry) => [entry.name, entry] as const))(
    "%s renders no JSON input beside the open shape",
    (_name, entry) => {
      render(<OperationForm entry={entry} references={capturedReferences()} onSubmit={() => {}} />);
      const check = () => {
        const found = jsonInputs().map((el) => `${entry.name}:${el.getAttribute("data-arg-path")}`);
        for (const path of found) expect(OPEN_SHAPES).toContain(path);
        // Nothing falls back to "no control".
        expect(document.querySelectorAll(".wb-field-opaque")).toHaveLength(0);
      };
      openEverything();
      check();
      // Every alternative of every choice in turn, each opened in full.
      const selectors = () =>
        Array.from(document.querySelectorAll<HTMLSelectElement>('[data-kind="choice"] select'));
      const seen = new Set<string>();
      for (let guard = 0; guard < 200; guard += 1) {
        const next = selectors().find((s) => !seen.has(s.getAttribute("data-arg-path") ?? ""));
        if (!next) break;
        const at = next.getAttribute("data-arg-path") ?? "";
        seen.add(at);
        const values = Array.from(next.options)
          .map((o) => o.value)
          .filter((v) => v !== "");
        for (const value of values) {
          const select = selectors().find((s) => s.getAttribute("data-arg-path") === at);
          if (!select) break;
          fireEvent.change(select, { target: { value } });
          openEverything();
          check();
        }
      }
      // Every input has a label tied to it, or a name of its own.
      const unnamed = Array.from(
        document.querySelectorAll<HTMLElement>("form input, form select, form textarea"),
      ).filter((el) => {
        if (el.getAttribute("aria-label")) return false;
        if (el.closest("label")) return false;
        const id = el.getAttribute("id");
        return !id || !document.querySelector(`label[for="${CSS.escape(id)}"]`);
      });
      expect(unnamed.map((el) => el.getAttribute("data-testid"))).toEqual([]);
    },
  );
});
