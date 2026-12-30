// Capture the answers of the assistant routes that the Assistant panel tests
// replay into `assistantPayloads.json` (read by `AssistantPanel.test.tsx`).
//
// Start the World Builder service from the repository root, on this machine,
// then run this file with Node 18 or later:
//
//   PAYMENTS_MOGUL_WB_DRAFTS_DIR=/tmp/wb-drafts \
//     python -m uvicorn engine.world_builder.service:app --port 8090
//   node world-builder-frontend/src/__tests__/fixtures/capture_assistant_payloads.mjs [service URL] [file]
//
// The service URL defaults to http://127.0.0.1:8090, the file to the fixture.
// `node world-builder-frontend/scripts/capture-fixtures.mjs` runs this capture
// with the others, and its `--check` compares the committed file with a new
// capture.
//
// The model is a scripted endpoint in this file: an OpenAI-compatible
// chat-completions server on the loopback interface that answers the steps it
// was given, in order (a tool call, then words; words alone; HTTP 401). The
// service must reach it, so it runs on this machine and, where a proxy is
// configured, with `NO_PROXY=127.0.0.1`. No request leaves the machine, and
// no key exists: the assistant is connected with a placeholder that the
// script then looks for in everything it captured.
//
// The draft is configs/prototype_v2_foundations_example.yaml opened as text,
// to which the page first applies a fee sequence with one fee (the draft is
// then invalid: the fee's creditor has no receipt). The assistant proposes a
// new price for that fee, which is the pending preview the entries show.
//
// Every entry is `{status, body}` exactly as the service answered. The script
// checks what the tests rely on, so a capture that would not show it fails
// here. It saves no draft.

import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";

import {
  FIXTURES,
  REPOSITORY,
  check,
  client,
  expectStatus,
  isMain,
  serviceUrl,
  writeFixture,
} from "./captureSupport.mjs";

export const ASSISTANT_FILE = resolve(FIXTURES, "assistantPayloads.json");
const WORLD = "prototype_v2_foundations_example.yaml";
const LABEL = "assistant-capture";
const MODEL = "capture-model";
/** Not a key: the scripted endpoint asks for none. Long enough for the
 *  service to treat it as one and mask it. */
const PLACEHOLDER_KEY = "capture-placeholder-not-a-key";

export const ASSISTANT_NOTE =
  "Answers of the assistant routes (and of the preview and session routes beside them) captured from the " +
  "running service (engine.world_builder.service) by capture_assistant_payloads.mjs, with a scripted " +
  "chat-completions endpoint on the loopback interface as the model. The draft is " +
  `configs/${WORLD} opened as text, after the page applied a fee sequence with one fee. Each entry is ` +
  "{status, body} exactly as the service answered. No key is in this file: the assistant was connected " +
  "with a placeholder, which the script looks for in what it captured. Regenerate with " +
  "`node world-builder-frontend/scripts/capture-fixtures.mjs`; do not edit by hand.";

// ------------------------------------------------------- the scripted model

const says = (content) => ({ role: "assistant", content });

/** The model previews one batch. */
const previews = (operations) => ({
  role: "assistant",
  content: null,
  tool_calls: [{
    id: "call_0",
    type: "function",
    function: { name: "preview_operations", arguments: JSON.stringify({ operations }) },
  }],
});

/** An endpoint that answers `script` in order. A step is a message, an
 *  `{http, body}` answer, or a function that returns one of the two. */
async function startModel(script) {
  const server = createServer(async (request, response) => {
    for await (const _chunk of request) { /* the request body is not read */ }
    let step = script.shift();
    if (typeof step === "function") step = await step();
    const [status, body] = step === undefined
      ? [500, { error: { message: "the capture script has no answer for this request" } }]
      : "http" in step
        ? [step.http, step.body]
        : [200, {
            id: "chatcmpl-capture",
            object: "chat.completion",
            model: MODEL,
            choices: [{ index: 0, message: step, finish_reason: "stop" }],
          }];
    const payload = JSON.stringify(body);
    response.writeHead(status, { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(payload) });
    response.end(payload);
  });
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  return {
    baseUrl: `http://127.0.0.1:${server.address().port}/v1`,
    stop: () => new Promise((done) => server.close(done)),
  };
}

// ---------------------------------------------------------------- the capture

export async function captureAssistantPayloads(base) {
  const call = client(base);
  const script = [];
  const model = await startModel(script);
  const out = {};
  let sessionId = null;
  try {
    const worldText = await readFile(resolve(REPOSITORY, "configs", WORLD), "utf-8");
    const opened = expectStatus(
      await call("POST", "/session/open", { yaml_text: worldText, label: LABEL }), 200, `POST /session/open (${WORLD})`).body;
    sessionId = opened.session_id;
    check(opened.valid === true && opened.assistant.connected === false, "the world opens valid, with no assistant");
    const assistant = `/session/${sessionId}/assistant`;
    const message = (text) => call("POST", `${assistant}/message`, { text });

    // The page gives the first profile a fee: what the assistant will price.
    const profileId = opened.document.parsed.pipeline.pipeline_profiles[0].pipeline_profile_id;
    const product = opened.document.parsed.world.vendor_agents
      .flatMap((vendor) => vendor.products)
      .find((candidate) => candidate.pipeline_profile_id === profileId);
    const role = Object.keys(product.pipeline_role_bindings.entity_roles)[0];
    const fee = { pipeline_profile_id: profileId, fee_id: "fee_capture" };
    const byPage = expectStatus(
      await call("POST", `/session/${sessionId}/preview`, {
        operations: [
          { op: "add_fee_sequence", args: { pipeline_profile_id: profileId, sequence_id: "seq_capture" } },
          {
            op: "add_fee",
            args: {
              ...fee,
              sequence_id: "seq_capture",
              beneficiary_role: role,
              non_payable_statement: true,
              settlement_value_date_policy: "same_day",
              count_cost: { amount: 0.1, currency: "USD" },
            },
          },
        ],
      }),
      200, "the fee the page adds").body;
    expectStatus(await call("POST", `/session/${sessionId}/apply`, { preview_id: byPage.preview_id }), 200, "applying the fee");

    // ------------------------------------------------------- not connected
    out.status_disconnected = expectStatus(await call("GET", assistant), 200, "the status before a connect");
    check(out.status_disconnected.body.connected === false, "no assistant is connected");
    out.message_not_connected = expectStatus(await message("Hello"), 409, "a message before a connect");

    // ------------------------------------------------------------- connect
    const connection = {
      provider_kind: "openai_compatible", base_url: model.baseUrl, model: MODEL, api_key: PLACEHOLDER_KEY,
    };
    const connect = (body) => call("POST", `${assistant}/connect`, body);
    out.connect_unsupported_kind = expectStatus(
      await connect({ ...connection, provider_kind: "another_kind" }), 400, "a provider kind the service lacks");
    out.connect_bad_base_url = expectStatus(
      await connect({ ...connection, base_url: "models.example.test/v1" }), 400, "a base URL without a scheme");
    check(out.connect_bad_base_url.body.field === "base_url", "the refusal names the field");
    out.connect_missing_field = expectStatus(
      await connect({ provider_kind: connection.provider_kind, base_url: connection.base_url }), 400, "a connect without key and model");
    out.connect_ok = expectStatus(await connect(connection), 200, "the connect");
    out.status_connected = expectStatus(await call("GET", assistant), 200, "the status after the connect");
    check(
      out.status_connected.body.connected === true && out.status_connected.body.key_scrubbed === true,
      "the assistant is connected and the service masks the placeholder",
    );

    // ------------------------------------------------------------ messages
    script.push(says("Which fee do you want to price, and what is the amount?"));
    out.message_text_only = await message("Price a fee.");
    if (out.message_text_only.status === 502) {
      throw new Error(
        `the service did not reach the scripted model at ${model.baseUrl} ` +
          `(${JSON.stringify(out.message_text_only.body).slice(0, 300)}); run the service on this machine, ` +
          "with NO_PROXY=127.0.0.1 where a proxy is configured",
      );
    }
    expectStatus(out.message_text_only, 200, "an answer in words");
    check(out.message_text_only.body.preview === null && out.message_text_only.body.proposals.length === 0, "words alone propose nothing");

    const priced = [{ op: "set_fee_price", args: { ...fee, count_cost: { amount: 0.25, currency: "USD" } } }];
    script.push(previews(priced), says("I previewed the change. It waits for your confirmation in World Builder."));
    out.message_with_preview = expectStatus(await message("Set the price of the fee to 0.25."), 200, "an answer with a preview");
    const proposed = out.message_with_preview.body;
    check(
      proposed.proposals.length === 1 && proposed.preview.origin === "assistant" &&
        proposed.preview.preview_id === proposed.proposals[0].preview_id,
      "the answer carries one proposal and its preview, made by the assistant",
    );
    check(proposed.proposals[0].valid === false && proposed.proposals[0].error_codes.length > 0, "the proposal has loader errors");
    check(
      Array.isArray(proposed.preview.route_mismatches) && Array.isArray(proposed.preview.companion_fixes),
      "the preview has route_mismatches and companion_fixes",
    );
    const previewId = proposed.preview.preview_id;
    out.get_preview = expectStatus(await call("GET", `/session/${sessionId}/preview/${previewId}`), 200, "the pending preview by id");
    check(JSON.stringify(out.get_preview.body) === JSON.stringify(proposed.preview), "the preview read by id is the one the answer carried");
    out.get_preview_missing = expectStatus(
      await call("GET", `/session/${sessionId}/preview/pv_nope`), 404, "a preview the session does not hold");

    // A batch the editor refuses: the model is told, and nothing is proposed.
    script.push(
      previews([{ op: "set_fee_price", args: { ...fee, fee_id: "fee_absent", amount_percentage: 0.01 } }]),
      says("The editor refused that batch: the profile has no such fee. Which fee did you mean?"),
    );
    out.message_refused_batch = expectStatus(await message("Price the other fee at one percent."), 200, "an answer after a refused batch");
    check(
      out.message_refused_batch.body.proposals.length === 0 && out.message_refused_batch.body.preview === null &&
        out.message_refused_batch.body.tool_calls.length === 1,
      "a refused batch is a tool call and no proposal",
    );

    script.push({ http: 401, body: { error: { message: "Incorrect API key provided", type: "invalid_request_error" } } });
    out.message_upstream_error = expectStatus(await message("Are you there?"), 502, "a model endpoint that answers 401");
    out.message_empty = expectStatus(await call("POST", `${assistant}/message`, { text: "" }), 400, "an empty message");

    // A second message while the model still answers the first.
    let second = null;
    script.push(async () => {
      second = await message("And another thing.");
      return says("Yes.");
    });
    expectStatus(await message("Are you there?"), 200, "the message the second one interrupted");
    out.message_busy = expectStatus(second, 409, "a message while one is being answered");
    check(out.message_busy.body.reason === "assistant_busy", "the second message is refused as busy");
    check(script.length === 0, "the model was asked as often as scripted");

    out.state_connected = expectStatus(await call("GET", `/session/${sessionId}`), 200, "the session with the proposal waiting");
    check(
      out.state_connected.body.assistant.connected === true &&
        out.state_connected.body.pending_previews.some((p) => p.preview_id === previewId && p.origin === "assistant"),
      "the session lists the assistant's preview as pending",
    );

    // The author confirms the proposal: its preview is then no longer pending.
    expectStatus(await call("POST", `/session/${sessionId}/apply`, { preview_id: previewId }), 200, "applying the proposal");
    out.get_preview_applied = expectStatus(
      await call("GET", `/session/${sessionId}/preview/${previewId}`), 409, "the applied preview by id");
    check(out.get_preview_applied.body.reason === "stale_preview", "an applied preview is stale");

    // ---------------------------------------------------------- disconnect
    out.disconnect = expectStatus(await call("POST", `${assistant}/disconnect`), 200, "the disconnect");
    out.status_after_disconnect = expectStatus(await call("GET", assistant), 200, "the status after the disconnect");
    check(out.status_after_disconnect.body.connected === false, "the disconnect drops the connection");
    out.status_unknown_session = expectStatus(await call("GET", "/session/nope/assistant"), 404, "the status of no session");
    out.close = expectStatus(
      await call("POST", `/session/${sessionId}/close`, { on_dirty: "discard" }), 200, "closing the session");
    sessionId = null;
  } finally {
    if (sessionId) await call("POST", `/session/${sessionId}/close`, { on_dirty: "discard" });
    await model.stop();
  }
  const fixture = { _note: ASSISTANT_NOTE, ...out };
  check(!JSON.stringify(fixture).includes(PLACEHOLDER_KEY), "the placeholder key is in no answer");
  return fixture;
}

if (isMain(import.meta.url)) {
  const base = serviceUrl(process.argv[2]);
  const file = process.argv[3] ? resolve(process.argv[3]) : ASSISTANT_FILE;
  const fixture = await captureAssistantPayloads(base);
  await writeFixture(file, fixture);
  console.log(`captured from ${base}`);
  console.log(`  ${file}: ${Object.keys(fixture).filter((key) => !key.startsWith("_")).join(", ")}`);
}
