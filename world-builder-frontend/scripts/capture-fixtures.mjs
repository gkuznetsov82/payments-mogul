// Capture the service answers the frontend tests replay:
//
//   src/__tests__/fixtures/kitCatalog.json       the catalog of GET /session/{id}/operations:
//                                                the kits, the operations, the groups and the
//                                                helpers (unused ids, `references` for the pickers)
//   src/__tests__/fixtures/inspectCaptured.json  answers of GET /session/{id}/inspect
//   src/__tests__/fixtures/kitRefusals.json      refusals of POST /session/{id}/preview that ask
//                                                the author for an argument of a kit: one that
//                                                lists candidates, one that names missing money
//                                                facts
//   src/__tests__/fixtures/editorPayloads.json   answers of the session API on an empty draft and
//                                                on a valid world, with the whole catalog (the
//                                                capture is fixtures/capture_editor_payloads.mjs)
//   src/__tests__/fixtures/assistantPayloads.json answers of the assistant routes, with a scripted
//                                                model endpoint on the loopback interface (the
//                                                capture is fixtures/capture_assistant_payloads.mjs)
//
// Start the World Builder service from the repository root, on this machine,
// with its drafts directory empty and somewhere disposable (a capture saves
// two drafts and removes them), then run this file with Node 18 or later (it
// uses the built-in `fetch`; it has no dependency):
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
// (`_note`, the capture time and what differs on every run aside: session,
// preview and draft ids, the time a draft was saved, the port of the scripted
// model) and exits 1 naming what differs. Run it after a change to the
// inspect payload, the kits, an operation's argument schema or the body of a
// preview or a session state; when it reports a difference, capture again.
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

import { ASSISTANT_FILE, captureAssistantPayloads } from "../src/__tests__/fixtures/capture_assistant_payloads.mjs";
import { EDITOR_FILE, captureEditorPayloads } from "../src/__tests__/fixtures/capture_editor_payloads.mjs";
import { fixtureText } from "../src/__tests__/fixtures/captureSupport.mjs";

const argv = process.argv.slice(2);
const CHECK = argv.includes("--check");
const positional = argv.filter((arg) => !arg.startsWith("--"));
const BASE = (positional[0] ?? "http://127.0.0.1:8090").replace(/\/+$/, "");
const TEMPLATE_ARG = positional[1] ?? null;
const FIXTURES = resolve(dirname(fileURLToPath(import.meta.url)), "..", "src", "__tests__", "fixtures");
const KIT_FILE = resolve(FIXTURES, "kitCatalog.json");
const INSPECT_FILE = resolve(FIXTURES, "inspectCaptured.json");
const REFUSAL_FILE = resolve(FIXTURES, "kitRefusals.json");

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
    // The whole catalog: the generated forms are tested against every
    // operation and kit, with the pickers reading `helpers.references`.
    kits = {
      status: catalog.status,
      kits: catalog.body.kits,
      operations: catalog.body.operations,
      groups: catalog.body.groups,
      helpers: catalog.body.helpers,
    };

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
  return { kits, inspectEntries, refusals: await captureRefusals(template, kits) };
}

/** A preview as a fixture entry: the batch, and the answer as it came. */
async function preview(sessionId, operations) {
  const answer = await call("POST", `/session/${sessionId}/preview`, { operations });
  return { request: "POST /session/{id}/preview", operations, status: answer.status, body: answer.body };
}

/** The refusals a kit form takes back (spec 97 §Fitting kits to existing
 *  routes, §Kits): a prepaid issuer kit on a draft whose instruments bind one
 *  role routes read to two different products, and the same kit without its
 *  money facts. The parties are read from `helpers.references`, not named. */
async function captureRefusals(template, catalog) {
  const references = catalog.helpers.references ?? {};
  const instruments = (references.product ?? []).filter((p) => p.instrument === true);
  // The roles existing routes read from the instrument.
  const readRoles = new Set(
    (references.outgoing_intent ?? [])
      .map((entry) => String(entry.destination_role ?? ""))
      .filter((role) => role.startsWith("ctx.instrument."))
      .map((role) => role.slice("ctx.instrument.".length)),
  );
  const bound = (product, role) =>
    (references.role ?? []).find((r) => r.product === product && r.id === role)?.selector ?? null;
  const [first, second] = instruments;
  const role = first && second
    ? [...readRoles].find((name) => bound(first.id, name)?.product_id && bound(second.id, name)?.product_id)
    : undefined;
  if (!role) throw new Error("the template has no two instruments that bind a role its routes read; give another template");
  const current = bound(first.id, role).product_id;
  const other = (references.product ?? []).find(
    (p) => p.id !== current && p.product_class === (references.product ?? []).find((q) => q.id === current)?.product_class,
  );
  const custodian = (references.product ?? []).find((p) => p.product_class === "CustodianProduct");
  const rail = bound(first.id, "funding_rail_product");
  if (!other || !custodian || !rail?.product_id) {
    throw new Error("the template lacks a second product of the role's class, a custodian or a funding rail");
  }
  const ids = catalog.helpers.suggested_ids;
  const issuer = {
    vendor_id: ids.vendor_id,
    product_id: ids.product_id,
    pipeline_profile_id: ids.pipeline_profile_id,
    funding_rail_product: { product_id: rail.product_id },
    correspondent_product: { product_id: custodian.id },
  };
  const openings = {
    customer_funds_cash_opening_amount: 0,
    settlement_claim_opening_amount: 0,
    fee_claim_opening_amount: 0,
  };

  const opened = expectStatus(
    await call("POST", "/session/open", { template }),
    200,
    `POST /session/open (template ${template})`,
  ).body;
  const sessionId = opened.session_id;
  try {
    // The second instrument binds the role to another product: two answers.
    const rebind = expectStatus(
      await call("POST", `/session/${sessionId}/preview`, {
        operations: [{
          op: "set_role_binding",
          args: { product_id: second.id, role, selector: { agent_id: other.vendor, product_id: other.id } },
        }],
      }),
      200,
      "previewing the second binding of the role",
    ).body;
    expectStatus(
      await call("POST", `/session/${sessionId}/apply`, { preview_id: rebind.preview_id }),
      200,
      "applying the second binding of the role",
    );
    const candidates = expectEntry(
      await preview(sessionId, [{ op: "kit_prepaid_issuer", args: { ...issuer, ...openings } }]),
      422,
      "a prepaid issuer kit with two candidate selectors for a role",
    );
    const listed = candidates.body?.refusal?.details?.candidates?.[`instrument_roles.${role}`];
    if (candidates.body?.refusal?.reason !== "missing_argument" || !Array.isArray(listed) || listed.length < 2) {
      throw new Error(`the kit did not ask to choose a selector for '${role}': ${JSON.stringify(candidates.body).slice(0, 400)}`);
    }
    const chosen = { ...issuer, ...openings, instrument_roles: { [role]: listed[0] } };
    // With the author's choice the same kit previews.
    const accepted = expectStatus(
      await call("POST", `/session/${sessionId}/preview`, {
        operations: [{ op: "kit_prepaid_issuer", args: chosen }],
      }),
      200,
      "the kit with the chosen selector",
    ).body;
    const moneyFacts = expectEntry(
      await preview(sessionId, [{
        op: "kit_prepaid_issuer",
        args: { ...issuer, instrument_roles: { [role]: listed[0] } },
      }]),
      422,
      "a prepaid issuer kit without its openings",
    );
    if (moneyFacts.body?.refusal?.reason !== "missing_money_fact") {
      throw new Error(`the kit did not name its missing money facts: ${JSON.stringify(moneyFacts.body).slice(0, 400)}`);
    }
    return {
      role,
      candidates,
      chosen: { operations: [{ op: "kit_prepaid_issuer", args: chosen }], status: 200, valid: accepted.valid },
      money_facts: moneyFacts,
    };
  } finally {
    await close(sessionId);
  }
}

function expectEntry(entry, status, what) {
  if (entry.status !== status) {
    throw new Error(`${what}: expected ${status}, got ${entry.status}: ${JSON.stringify(entry.body).slice(0, 400)}`);
  }
  return entry;
}

// ------------------------------------------------------------------- compare

/** The fixture without what differs on every run: the note, the capture
 *  time, the ids the service makes up (sessions, previews, drafts), the time
 *  a draft was saved and the port of the scripted model endpoint. */
function comparable(fixture) {
  const { _note: _ignoredNote, _captured_at: _ignoredTime, ...rest } = fixture;
  return JSON.parse(
    JSON.stringify(rest)
      .replace(/\b(sess|prev|draft)_[0-9a-f]{12}\b/g, "$1_*")
      .replace(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00/g, "*")
      .replace(/(http:\/\/127\.0\.0\.1):\d+/g, "$1:*"),
  );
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
const committedRefusals = await readCommitted(REFUSAL_FILE);
const template = await chooseTemplate(committedInspect ?? committedKits);
const { kits, inspectEntries, refusals } = await capture(template);
const editorFixture = await captureEditorPayloads(BASE);
const assistantFixture = await captureAssistantPayloads(BASE);
const committedEditor = await readCommitted(EDITOR_FILE);
const committedAssistant = await readCommitted(ASSISTANT_FILE);
const when = new Date().toISOString();
const how =
  "Regenerate with `node world-builder-frontend/scripts/capture-fixtures.mjs`; do not edit by hand.";
const kitFixture = {
  _note:
    "The catalog of GET /session/{id}/operations ('kits', 'operations', 'groups', 'helpers' with " +
    "'references'), captured from the running " +
    `service (engine.world_builder.service) on a session opened from the template '_template'. ${how}`,
  _template: template,
  _captured_at: when,
  ...kits,
};
const refusalFixture = {
  _note:
    "Refusals of POST /session/{id}/preview that ask the author for an argument of a kit, captured from the " +
    "running service (engine.world_builder.service) on a session opened from the template '_template' in " +
    "which a second instrument was given another product for the role 'role': 'candidates' lists the " +
    "selectors to choose from, 'chosen' is the batch that previews once one is chosen, 'money_facts' names " +
    `the openings that were not given. ${how}`,
  _template: template,
  _captured_at: when,
  ...refusals,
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
    ["kitRefusals.json", committedRefusals, refusalFixture],
    ["editorPayloads.json", committedEditor, editorFixture],
    ["assistantPayloads.json", committedAssistant, assistantFixture],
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
await writeFile(REFUSAL_FILE, fixtureText(refusalFixture));
await writeFile(EDITOR_FILE, fixtureText(editorFixture));
await writeFile(ASSISTANT_FILE, fixtureText(assistantFixture));
console.log(`captured from ${BASE}, template '${template}', at ${when}`);
console.log(`  ${KIT_FILE}: ${kits.kits.length} kits, ${kits.operations.length} operations`);
console.log(`  ${INSPECT_FILE}: ${Object.keys(inspectEntries).join(", ")}`);
console.log(`  ${REFUSAL_FILE}: ${Object.keys(refusals).join(", ")}`);
for (const [file, fixture] of [[EDITOR_FILE, editorFixture], [ASSISTANT_FILE, assistantFixture]]) {
  console.log(`  ${file}: ${Object.keys(fixture).filter((key) => !key.startsWith("_")).join(", ")}`);
}
