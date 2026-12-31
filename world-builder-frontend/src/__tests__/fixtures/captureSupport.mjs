// What the capture scripts of this directory share: a client of the running
// World Builder service, the text a fixture is written as, and the care taken
// with the drafts directory of the service that is captured from.
//
// Node 18 or later (the built-in `fetch`); no dependency.

import { existsSync } from "node:fs";
import { rm, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

export const FIXTURES = dirname(fileURLToPath(import.meta.url));
export const REPOSITORY = resolve(FIXTURES, "..", "..", "..", "..");
export const DEFAULT_SERVICE = "http://127.0.0.1:8090";

/** How a drafts directory is written in a fixture, whatever directory the
 *  capturing service saved to. */
export const DRAFTS_DIRECTORY_STAND_IN = "/home/author/.payments-mogul/world-builder/drafts";

export const serviceUrl = (given) => (given ?? DEFAULT_SERVICE).replace(/\/+$/, "");

/** True when the module at `metaUrl` is the file Node was started with. */
export function isMain(metaUrl) {
  return Boolean(process.argv[1]) && metaUrl === pathToFileURL(resolve(process.argv[1])).href;
}

/** `call(method, path, body)` against one service: `{status, body}` with the
 *  body exactly as the service answered. */
export function client(base) {
  return async function call(method, path, body) {
    const res = await fetch(base + path, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const text = await res.text();
    try {
      return { status: res.status, body: text ? JSON.parse(text) : null };
    } catch {
      throw new Error(`${method} ${path}: the answer (${res.status}) is not JSON: ${text.slice(0, 200)}`);
    }
  };
}

export function expectStatus(answer, status, what) {
  if (answer.status !== status) {
    throw new Error(`${what}: expected ${status}, got ${answer.status}: ${JSON.stringify(answer.body).slice(0, 600)}`);
  }
  return answer;
}

export function check(condition, what) {
  if (!condition) throw new Error(`the capture would not show what the tests rely on: ${what}`);
}

/** The fixture as text: one top-level entry per line (one item per line in a
 *  list), so a later capture reads as a diff of the entries that changed. */
export function fixtureText(fixture) {
  const lines = Object.entries(fixture).map(([key, value]) => {
    const text = Array.isArray(value)
      ? `[\n${value.map((item) => `  ${JSON.stringify(item)}`).join(",\n")}\n ]`
      : JSON.stringify(value);
    return ` ${JSON.stringify(key)}: ${text}`;
  });
  return `{\n${lines.join(",\n")}\n}\n`;
}

export async function writeFixture(file, fixture) {
  await writeFile(file, fixtureText(fixture));
}

/** The drafts directory of the service, which a capture that saves a draft
 *  needs empty and disposable: a draft of the capture must not land among an
 *  author's drafts, and the listing the capture keeps must hold its drafts
 *  only. Refuses otherwise. */
export async function disposableDraftsDirectory(call) {
  const listed = expectStatus(await call("GET", "/drafts"), 200, "GET /drafts").body;
  const usual = resolve(homedir(), ".payments-mogul", "world-builder", "drafts");
  if (resolve(listed.directory) === usual) {
    throw new Error(
      `the service saves drafts to ${listed.directory}; start it with PAYMENTS_MOGUL_WB_DRAFTS_DIR ` +
        "naming an empty directory somewhere disposable",
    );
  }
  if (listed.drafts.length > 0) {
    throw new Error(
      `the drafts directory of the service (${listed.directory}) holds ${listed.drafts.length} draft(s); ` +
        "start the service with PAYMENTS_MOGUL_WB_DRAFTS_DIR naming an empty directory",
    );
  }
  return listed.directory;
}

/** Remove the draft files a capture saved (the `path` of each save answer),
 *  so the next capture finds the directory empty again. */
export async function removeDraftFiles(paths) {
  for (const path of paths) {
    if (path && existsSync(path)) await rm(path, { force: true });
  }
}

/** The fixture with every mention of `directory` written as the stand-in. */
export function withDraftsDirectoryStandIn(fixture, directory) {
  const inJson = (text) => JSON.stringify(text).slice(1, -1);
  return JSON.parse(JSON.stringify(fixture).split(inJson(directory)).join(inJson(DRAFTS_DIRECTORY_STAND_IN)));
}

export const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
