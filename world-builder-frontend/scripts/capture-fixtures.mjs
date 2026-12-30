// Capture the service answers the frontend tests replay:
//
//   src/__tests__/fixtures/kitCatalog.json       the kits of GET /session/{id}/operations
//   src/__tests__/fixtures/inspectCaptured.json  answers of GET /session/{id}/inspect
//
// Start the World Builder service from the repository root, with its drafts
// directory somewhere disposable, then run this file with Node 18 or later
// (it uses the built-in `fetch`; it has no dependency):
//
//   PAYMENTS_MOGUL_WB_DRAFTS_DIR=/tmp/wb-drafts \
//     python -m uvicorn engine.world_builder.service:app --port 8090
//   node world-builder-frontend/scripts/capture-fixtures.mjs [service URL] [template]
//
// The service URL defaults to http://127.0.0.1:8090. The template (a name of
// `GET /templates`) defaults to the one the committed files were captured
// from, which they record as `_template`. Every inspect entry is
// `{request, status, body}` with the body exactly as the service answered;
// nothing is edited. Session ids differ on every run.
//
//   node world-builder-frontend/scripts/capture-fixtures.mjs --check [service URL] [template]
//
// writes nothing: it captures again, compares with the committed files
// (session ids, `_note` and the capture time aside) and exits 1 naming what
// differs. Run it after a change to the inspect payload, the kits or an
// operation's argument schema; when it reports a difference, capture again.
//
// The selections are chosen by what the service says about the world, not by
// id, so the capture follows the template when its ids change: the first
// product the service calls a prepaid issuer, the first it calls a channel,
// the first banked Pop, the first path-sink profile, the first fee with a
// non-payment step, and the first product link of that Pop. The tests read
// the ids from the captured answers.

import { readFile, writeFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const argv = process.argv.slice(2);
const CHECK = argv.includes("--check");
const positional = argv.filter((arg) => !arg.startsWith("--"));
const BASE = (positional[0] ?? "http://127.0.0.1:8090").replace(/\/+$/, "");
const TEMPLATE_ARG = positional[1] ?? null;
const FIXTURES = resolve(dirname(fileURLToPath(import.meta.url)), "..", "src", "__tests__", "fixtures");
const KIT_FILE = resolve(FIXTURES, "kitCatalog.json");
const INSPECT_FILE = resolve(FIXTURES, "inspectCaptured.json");

async function call(method, path, body) {
  const res = await fetch(BASE + path, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  let parsed = null;
  try {
    parsed = text ? JSON.parse(text) : null;
  } catch {
    throw new Error(`${method} ${path}: the answer (${res.status}) is not JSON: ${text.slice(0, 200)}`);
  }
  return { status: res.status, body: parsed };
}

function expectStatus(answer, status, what) {
  if (answer.status !== status) {
    throw new Error(`${what}: expected ${status}, got ${answer.status}: ${JSON.stringify(answer.body).slice(0, 400)}`);
  }
  return answer;
}

const inspectQuery = (params) =>
  Object.entries(params)
    .map(([key, value]) => `${key}=${encodeURIComponent(value)}`)
    .join("&");

/** One inspect answer as a fixture entry. `request` names the route with
 *  `{id}` for the session id, which differs on every run. */
async function inspect(sessionId, params) {
  const query = inspectQuery(params);
  const answer = await call("GET", `/session/${sessionId}/inspect?${query}`);
  return { request: `GET /session/{id}/inspect?${query}`, status: answer.status, body: answer.body };
}

/** Every node of the session's analysis, topology first, then the pipeline views. */
function analysisNodes(analysis) {
  const lists = [
    analysis?.graph?.nodes ?? [],
    ...(analysis?.pipeline_views ?? []).map((view) => view.nodes ?? []),
    analysis?.pipeline_aggregate?.nodes ?? [],
  ];
  const seen = new Set();
  const nodes = [];
  for (const node of lists.flat()) {
    if (seen.has(node.id)) continue;
    seen.add(node.id);
    nodes.push(node);
  }
  return nodes;
}

const rowsOf = (payload) => (payload.sections ?? []).flatMap((section) => section.rows ?? []);

/** The first node of `kind` whose inspect answer satisfies `accept`. */
async function pick(sessionId, nodes, kind, accept, what) {
  for (const node of nodes.filter((candidate) => candidate.kind === kind)) {
    const entry = await inspect(sessionId, { node_id: node.id });
    if (entry.status === 200 && accept(entry.body)) return entry;
  }
  throw new Error(`the template has no ${what}; give another template`);
}

async function chooseTemplate(committed) {
  const template = TEMPLATE_ARG ?? committed?._template ?? null;
  if (template) return template;
  const listed = (await call("GET", "/templates")).body?.templates ?? [];
  throw new Error(`name the template to capture from; the service lists: ${listed.join(", ")}`);
}

async function close(sessionId) {
  await call("POST", `/session/${sessionId}/close`, { on_dirty: "discard" });
}

async function capture(template) {
  const opened = expectStatus(
    await call("POST", "/session/open", { template }),
    200,
    `POST /session/open (template ${template})`,
  ).body;
  const sessionId = opened.session_id;
  const inspectEntries = {};
  let kits;
  try {
    const catalog = expectStatus(
      await call("GET", `/session/${sessionId}/operations`),
      200,
      "GET /session/{id}/operations",
    );
    kits = { status: catalog.status, kits: catalog.body.kits };

    const nodes = analysisNodes(opened.analysis);
    const shaped = (kit) => (payload) => payload.shape?.kit === kit;
    inspectEntries.product_issuer = await pick(
      sessionId, nodes, "product", shaped("kit_prepaid_issuer"), "product the service calls a prepaid issuer");
    inspectEntries.product_channel = await pick(
      sessionId, nodes, "product", shaped("kit_channel"), "product the service calls a channel");
    inspectEntries.pop = await pick(sessionId, nodes, "pop", shaped("kit_bank_pop"), "banked Pop");
    inspectEntries.fee = await pick(
      sessionId,
      nodes,
      "pv_fee",
      // A fee with a non-payment step: a row that carries the step's event type.
      (payload) => rowsOf(payload).some((row) => (row.fields ?? []).some((field) => field.key === "event_type")),
      "fee with a non-payment step",
    );
    inspectEntries.profile = await pick(
      sessionId, nodes, "pipeline_profile", shaped("kit_path_sink"), "profile the service calls a path sink");
    const popNode = inspectEntries.pop.body.node_id;
    const link = (opened.analysis?.graph?.edges ?? []).find(
      (edge) => edge.kind === "linked_to" && edge.source === popNode,
    );
    if (!link) throw new Error(`the banked Pop of the template holds no instrument; give another template`);
    inspectEntries.product_link_edge = expectEntry(
      await inspect(sessionId, { edge_source: link.source, edge_target: link.target, edge_kind: link.kind }),
      200,
      "the first product link of the banked Pop",
    );
    // A node id no analysis has: a kind prefix with nothing after it.
    inspectEntries.node_not_found = expectEntry(
      await inspect(sessionId, { node_id: "product:" }),
      404,
      "a node the draft lacks",
    );
  } finally {
    await close(sessionId);
  }

  // A draft whose text is not a YAML mapping has no fields to show.
  const broken = expectStatus(
    await call("POST", "/session/open", { yaml_text: "- not\n- a mapping\n", label: "capture-fixtures" }),
    200,
    "POST /session/open (text that is not a mapping)",
  ).body;
  try {
    inspectEntries.document_unparsed = expectEntry(
      await inspect(broken.session_id, { node_id: inspectEntries.pop.body.node_id }),
      409,
      "a draft that does not parse",
    );
  } finally {
    await close(broken.session_id);
  }
  return { kits, inspectEntries };
}

function expectEntry(entry, status, what) {
  if (entry.status !== status) {
    throw new Error(`${what}: expected ${status}, got ${entry.status}: ${JSON.stringify(entry.body).slice(0, 400)}`);
  }
  return entry;
}

// ------------------------------------------------------------------- compare

/** The fixture without what differs on every run: the note, the capture time
 *  and session ids. */
function comparable(fixture) {
  const { _note: _ignoredNote, _captured_at: _ignoredTime, ...rest } = fixture;
  return JSON.parse(JSON.stringify(rest).replace(/sess_[0-9a-f]+/g, "sess_*"));
}

/** The fixture as text: one top-level entry per line (one kit per line in a
 *  list), so a later capture reads as a diff of the entries that changed. */
function fixtureText(fixture) {
  const lines = Object.entries(fixture).map(([key, value]) => {
    const text = Array.isArray(value)
      ? `[\n${value.map((item) => `  ${JSON.stringify(item)}`).join(",\n")}\n ]`
      : JSON.stringify(value);
    return ` ${JSON.stringify(key)}: ${text}`;
  });
  return `{\n${lines.join(",\n")}\n}\n`;
}

/** Paths at which two JSON values differ, at most `limit` of them. */
function differences(committed, live, path = "", out = [], limit = 12) {
  if (out.length >= limit) return out;
  if (JSON.stringify(committed) === JSON.stringify(live)) return out;
  const bothObjects =
    committed !== null && live !== null && typeof committed === "object" && typeof live === "object" &&
    Array.isArray(committed) === Array.isArray(live);
  if (!bothObjects) {
    out.push(`${path || "/"}: committed ${JSON.stringify(committed)?.slice(0, 80)} · service ${JSON.stringify(live)?.slice(0, 80)}`);
    return out;
  }
  for (const key of new Set([...Object.keys(committed), ...Object.keys(live)])) {
    if (!(key in committed)) out.push(`${path}/${key}: only the service has it`);
    else if (!(key in live)) out.push(`${path}/${key}: only the committed file has it`);
    else differences(committed[key], live[key], `${path}/${key}`, out, limit);
    if (out.length >= limit) break;
  }
  return out;
}

async function readCommitted(file) {
  try {
    return JSON.parse(await readFile(file, "utf-8"));
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------------- main

const committedKits = await readCommitted(KIT_FILE);
const committedInspect = await readCommitted(INSPECT_FILE);
const template = await chooseTemplate(committedInspect ?? committedKits);
const { kits, inspectEntries } = await capture(template);
const when = new Date().toISOString();
const how =
  "Regenerate with `node world-builder-frontend/scripts/capture-fixtures.mjs`; do not edit by hand.";
const kitFixture = {
  _note:
    "The kits of GET /session/{id}/operations (the 'kits' list of the catalog), captured from the running " +
    `service (engine.world_builder.service) on a session opened from the template '_template'. ${how}`,
  _template: template,
  _captured_at: when,
  ...kits,
};
const inspectFixture = {
  _note:
    "Answers of GET /session/{id}/inspect captured from the running service (engine.world_builder.service) " +
    "on a session opened from the template '_template', revision 0; 'document_unparsed' is from a session " +
    "opened from text that is not a YAML mapping. Each entry is {request, status, body} exactly as the " +
    `service answered. ${how}`,
  _template: template,
  _captured_at: when,
  ...inspectEntries,
};

if (CHECK) {
  let drift = 0;
  for (const [name, committed, live] of [
    ["kitCatalog.json", committedKits, kitFixture],
    ["inspectCaptured.json", committedInspect, inspectFixture],
  ]) {
    const found = committed === null ? ["the committed file is missing or is not JSON"] : differences(comparable(committed), comparable(live));
    if (found.length === 0) {
      console.log(`${name}: equal to what the service answers`);
      continue;
    }
    drift += 1;
    console.log(`${name}: differs from what the service answers`);
    for (const line of found) console.log(`  ${line}`);
  }
  process.exit(drift === 0 ? 0 : 1);
}

await writeFile(KIT_FILE, fixtureText(kitFixture));
await writeFile(INSPECT_FILE, fixtureText(inspectFixture));
console.log(`captured from ${BASE}, template '${template}', at ${when}`);
console.log(`  ${KIT_FILE}: ${kits.kits.length} kits`);
console.log(`  ${INSPECT_FILE}: ${Object.keys(inspectEntries).join(", ")}`);
