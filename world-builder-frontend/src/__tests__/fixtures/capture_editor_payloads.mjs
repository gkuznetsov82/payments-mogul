// Capture the answers of the session API that the editor tests replay into
// `editorPayloads.json` (read by `editorHarness.ts`).
//
// Start the World Builder service from the repository root, on this machine,
// with an empty drafts directory somewhere disposable, then run this file
// with Node 18 or later:
//
//   PAYMENTS_MOGUL_WB_DRAFTS_DIR=/tmp/wb-drafts \
//     python -m uvicorn engine.world_builder.service:app --port 8090
//   node world-builder-frontend/src/__tests__/fixtures/capture_editor_payloads.mjs [service URL] [file]
//
// The service URL defaults to http://127.0.0.1:8090, the file to the fixture.
// `node world-builder-frontend/scripts/capture-fixtures.mjs` runs this capture
// with the others, and its `--check` compares the committed file with a new
// capture.
//
// Three drafts are driven, each through the routes the page uses:
//
//   an empty draft (the template `blank_v3`): the catalog, two refused
//   previews, a previewed and applied batch of two operations (a profile, and
//   a vendor with a product on it), a stale apply, a refused export, a dirty
//   close, undo, a second undo, redo, a save with a label, the drafts
//   listing, the close, and the draft opened again;
//
//   a second empty draft, saved unchanged, so the listing holds two drafts;
//
//   a valid world (configs/prototype_v0.yaml, opened as text): the export, a
//   refused delete of a vendor a Pop still links to, the same delete as a
//   cascade, and two previews that state a money fact.
//
// The ids the batches name are read from the service: the unused ids of the
// catalog for the new vendor, product and profile, and the first Pop of the
// valid world with its first instrument and its first channel.
//
// Every entry is `{status, body}` with the body exactly as the service
// answered, with one cut: the drafts directory of the capturing service is
// written as a stand-in path (`captureSupport.mjs`). The script checks what
// the tests rely on, so a capture that would not show it fails here. The
// draft files it saves are removed at the end.

import { readFile } from "node:fs/promises";
import { resolve } from "node:path";

import {
  DRAFTS_DIRECTORY_STAND_IN,
  FIXTURES,
  REPOSITORY,
  check,
  client,
  disposableDraftsDirectory,
  expectStatus,
  isMain,
  removeDraftFiles,
  serviceUrl,
  sleep,
  withDraftsDirectoryStandIn,
  writeFixture,
} from "./captureSupport.mjs";

export const EDITOR_FILE = resolve(FIXTURES, "editorPayloads.json");
const EMPTY_TEMPLATE = "blank_v3";
const VALID_WORLD = "prototype_v0.yaml";
const SAVED_LABEL = "first steps";
const OTHER_LABEL = "my draft";

export const EDITOR_NOTE =
  "Answers of the session API captured from the running service (engine.world_builder.service) by " +
  "capture_editor_payloads.mjs: an empty draft (template 'blank_v3') driven through preview, apply, " +
  "undo, redo, save and close, and the valid world configs/prototype_v0.yaml opened as text. Each " +
  "entry is {status, body} exactly as the service answered, `catalog` whole, with one cut: the drafts " +
  `directory of the capturing service is written as '${DRAFTS_DIRECTORY_STAND_IN}'. Regenerate with ` +
  "`node world-builder-frontend/scripts/capture-fixtures.mjs`; do not edit by hand.";

const codes = (body) => body.validation.errors.map((error) => error.code);

/** A successful preview carries both editor findings, possibly empty. */
function findingsOf(body, what) {
  check(Array.isArray(body.route_mismatches), `${what}: the preview has route_mismatches`);
  check(Array.isArray(body.companion_fixes), `${what}: the preview has companion_fixes`);
  return body;
}

export async function captureEditorPayloads(base) {
  const call = client(base);
  const open = async (body, what) => expectStatus(await call("POST", "/session/open", body), 200, what);
  const preview = (sessionId, operations) => call("POST", `/session/${sessionId}/preview`, { operations });
  const discard = (sessionId) => call("POST", `/session/${sessionId}/close`, { on_dirty: "discard" });

  const directory = await disposableDraftsDirectory(call);
  const saved = [];
  const out = {};
  const sessions = [];
  try {
    out.templates = expectStatus(await call("GET", "/templates"), 200, "GET /templates");
    check(out.templates.body.templates.includes(EMPTY_TEMPLATE), `the service has the template '${EMPTY_TEMPLATE}'`);

    // ------------------------------------------------------ the empty draft
    out.open_blank = await open({ template: EMPTY_TEMPLATE }, `POST /session/open (template ${EMPTY_TEMPLATE})`);
    const blank = out.open_blank.body.session_id;
    sessions.push(blank);
    check(out.open_blank.body.valid === false && out.open_blank.body.dirty === false, "the empty draft is invalid and clean");
    check(codes(out.open_blank.body).includes("E_WORLD_MISSING_VENDOR"), "the empty draft lacks a vendor");

    out.catalog = expectStatus(await call("GET", `/session/${blank}/operations`), 200, "GET /session/{id}/operations");
    const { vendor_id, product_id, pipeline_profile_id } = out.catalog.body.helpers.suggested_ids;
    check(out.catalog.body.kits.length > 0, "the catalog lists kits");
    check(out.catalog.body.helpers.references !== undefined, "the catalog has helpers.references");

    const product = { product_id, product_label: "First Product", product_class: "GenericProduct" };
    const vendor = (withProduct) => ({
      op: "create_vendor",
      args: { vendor_id, vendor_label: "First Vendor", product: withProduct },
    });
    // A product of a class that binds a profile, without one.
    out.preview_refused_missing_field = expectStatus(
      await preview(blank, [vendor(product)]), 422, "a vendor whose product names no profile");
    check(
      out.preview_refused_missing_field.body.refusal.reason === "missing_required_field" &&
        out.preview_refused_missing_field.body.refusal.details.companion === "create_profile",
      "the refusal names the missing field and its companion operation",
    );
    // The same product on a profile the draft lacks.
    out.preview_refused_not_found = expectStatus(
      await preview(blank, [vendor({ ...product, pipeline_profile_id })]), 422, "a vendor on a profile the draft lacks");
    check(out.preview_refused_not_found.body.refusal.reason === "not_found", "the refusal is not_found");

    const batch = [
      { op: "create_profile", args: { pipeline_profile_id } },
      vendor({ ...product, pipeline_profile_id }),
    ];
    out.preview_vendor = expectStatus(await preview(blank, batch), 200, "the profile and the vendor as one batch");
    findingsOf(out.preview_vendor.body, "preview_vendor");
    check(out.preview_vendor.body.valid === false, "the draft with one vendor and no Pop is still invalid");

    out.export_refused = expectStatus(await call("POST", `/session/${blank}/export`), 409, "the export of an invalid draft");
    const previewId = out.preview_vendor.body.preview_id;
    out.apply_vendor = expectStatus(
      await call("POST", `/session/${blank}/apply`, { preview_id: previewId }), 200, "applying the batch");
    check(out.apply_vendor.body.undo_depth === 1 && out.apply_vendor.body.dirty === true, "the applied draft is dirty with one undo step");
    out.apply_stale = expectStatus(
      await call("POST", `/session/${blank}/apply`, { preview_id: previewId }), 409, "applying the same preview again");
    out.close_dirty = expectStatus(await call("POST", `/session/${blank}/close`, {}), 409, "closing the dirty draft");
    out.undo_vendor = expectStatus(await call("POST", `/session/${blank}/undo`), 200, "undo");
    check(out.undo_vendor.body.undo_depth === 0 && out.undo_vendor.body.redo_depth === 1, "undo leaves one redo step");
    out.undo_nothing = expectStatus(await call("POST", `/session/${blank}/undo`), 409, "a second undo");
    out.redo_vendor = expectStatus(await call("POST", `/session/${blank}/redo`), 200, "redo");

    // A second draft, saved first, so the listing holds two. The listing is
    // newest first by the second: wait until the next save is later.
    const other = (await open({ template: EMPTY_TEMPLATE }, "a second empty draft")).body.session_id;
    sessions.push(other);
    const otherSaved = expectStatus(
      await call("POST", `/session/${other}/save`, { label: OTHER_LABEL }), 200, "saving the second draft");
    saved.push(otherSaved.body.path);
    await discard(other);
    await sleep(1100);

    out.save_invalid = expectStatus(
      await call("POST", `/session/${blank}/save`, { label: SAVED_LABEL }), 200, "saving the invalid draft");
    saved.push(out.save_invalid.body.path);
    check(out.save_invalid.body.valid === false && out.save_invalid.body.includes_history === true, "an invalid draft is saved with its history");
    out.state_after_save = expectStatus(await call("GET", `/session/${blank}`), 200, "the session after the save");
    check(out.state_after_save.body.dirty === false && out.state_after_save.body.label === SAVED_LABEL, "the saved draft is clean and carries the label");
    out.drafts = expectStatus(await call("GET", "/drafts"), 200, "GET /drafts");
    check(
      JSON.stringify(out.drafts.body.drafts.map((draft) => draft.label)) === JSON.stringify([SAVED_LABEL, OTHER_LABEL]),
      "the listing holds the two drafts of this capture, newest first",
    );
    out.close_clean = expectStatus(await call("POST", `/session/${blank}/close`, {}), 200, "closing the saved draft");
    out.open_draft = await open({ draft_id: out.save_invalid.body.draft_id }, "opening the saved draft");
    sessions.push(out.open_draft.body.session_id);
    check(out.open_draft.body.undo_depth === 1, "the draft opens with its history");
    await discard(out.open_draft.body.session_id);

    // ------------------------------------------------------ the valid world
    const worldText = await readFile(resolve(REPOSITORY, "configs", VALID_WORLD), "utf-8");
    out.open_valid = await open({ yaml_text: worldText, label: VALID_WORLD }, `POST /session/open (${VALID_WORLD})`);
    const valid = out.open_valid.body.session_id;
    sessions.push(valid);
    check(out.open_valid.body.valid === true && out.open_valid.body.exportable === true, "the world is valid");
    out.export_ok = expectStatus(await call("POST", `/session/${valid}/export`), 200, "the export of the valid world");

    const pop = out.open_valid.body.document.parsed.world.pops[0];
    const channel = pop.channel_links[0];
    const instrument = pop.product_links[0];
    const deleteVendor = (args) => ({ op: "delete_vendor", args: { vendor_id: channel.vendor_id, ...args } });
    out.preview_delete_vendor_refuse = expectStatus(
      await preview(valid, [deleteVendor({})]), 422, "deleting a vendor a Pop links to");
    const details = out.preview_delete_vendor_refuse.body.refusal.details;
    check(
      out.preview_delete_vendor_refuse.body.refusal.reason === "references_remain" &&
        details.references.length === 1 && details.choices.includes("cascade"),
      "the delete is refused with one remaining reference and the cascade among its paths",
    );
    out.preview_delete_vendor_cascade = expectStatus(
      await preview(valid, [deleteVendor({ on_reference: "cascade" })]), 200, "the same delete as a cascade");
    findingsOf(out.preview_delete_vendor_cascade.body, "preview_delete_vendor_cascade");
    check(out.preview_delete_vendor_cascade.body.removed.length === 3, "the cascade removes the link, the vendor and its product");

    out.preview_set_own_funds = expectStatus(
      await preview(valid, [{ op: "set_own_funds", args: { pop_id: pop.pop_id, opening_amount: 250 } }]),
      200, "the opening amount of a Pop");
    out.preview_update_product_link = expectStatus(
      await preview(valid, [{
        op: "update_product_link",
        args: { pop_id: pop.pop_id, product_id: instrument.product_id, load_target_amount: 150 },
      }]),
      200, "the load target of a link");
    for (const name of ["preview_set_own_funds", "preview_update_product_link"]) {
      findingsOf(out[name].body, name);
      check(out[name].body.money_facts.length === 1 && out[name].body.valid === true, `${name} is valid and states one money fact`);
    }
    // None of these previews was applied: the world is as it was opened.
    const after = expectStatus(await call("GET", `/session/${valid}`), 200, "the valid world after the previews").body;
    check(after.revision === out.open_valid.body.revision && after.dirty === false, "the valid world is unchanged");
  } finally {
    for (const sessionId of sessions) await discard(sessionId);
    await removeDraftFiles(saved);
  }
  return withDraftsDirectoryStandIn({ _note: EDITOR_NOTE, ...out }, directory);
}

if (isMain(import.meta.url)) {
  const base = serviceUrl(process.argv[2]);
  const file = process.argv[3] ? resolve(process.argv[3]) : EDITOR_FILE;
  const fixture = await captureEditorPayloads(base);
  await writeFixture(file, fixture);
  console.log(`captured from ${base}`);
  console.log(`  ${file}: ${Object.keys(fixture).filter((key) => !key.startsWith("_")).join(", ")}`);
}
