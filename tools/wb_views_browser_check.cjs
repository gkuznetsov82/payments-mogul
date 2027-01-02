#!/usr/bin/env node
/* World Builder views: browser check of chapter 104 acceptance criteria 1-10.
 *
 * docs/spec/104-world-builder-views.md is the contract. This script drives the
 * World Builder page of a RUNNING service in Chromium, with the default world
 * (template `prototype_v3_runtime_example`) open, and checks what a browser
 * can show of each criterion: what is on each view, where it is laid out at
 * the given viewport size, whether text can be read, and what the graph
 * camera and the minimap do. The expectations are the sentences of the
 * chapter; the numbers this script adds to make "readable" and "uses the
 * width" checkable are the constants below.
 *
 * RUN
 *   1. start the service (it serves the committed bundle at GET /):
 *        python -m uvicorn engine.world_builder.service:app --port 8090
 *   2. run the check, once per viewport size the chapter names:
 *        NODE_PATH=<dir that holds node_modules/playwright> \
 *          node tools/wb_views_browser_check.cjs http://127.0.0.1:8090 1280x800
 *        NODE_PATH=... node tools/wb_views_browser_check.cjs http://127.0.0.1:8090 1024x768
 *      options: --screenshots <dir>   save a PNG of each step (deviceScaleFactor 1)
 *               --help
 *
 * Playwright (`npm i playwright && npx playwright install chromium`) must be
 * resolvable by `require('playwright')`: installed next to this script, or
 * through NODE_PATH.
 *
 * WHAT IT DOES TO THE SERVICE
 *   The service keeps one draft for its page. The script closes that draft
 *   WITHOUT saving (discard), opens the template through the page, applies one
 *   invalid batch through the session API to see the hard-error banner, undoes
 *   it through the page, closes the draft and leaves the service with no draft
 *   open. It saves no draft file. Do not point it at a service whose open
 *   draft you want to keep.
 *
 * OUTPUT
 *   One line per check: PASS | FAIL | INFO, the criterion, what was checked
 *   and what was measured. INFO is a measurement the criteria do not bind (at
 *   this viewport size, or at all); it never fails the run. The last line is
 *   `RESULT <width>x<height>: n PASS, n FAIL, n INFO`.
 *   Exit code 0: no FAIL. 1: at least one FAIL. 2: the check could not run
 *   (usage, Playwright absent, service not reachable).
 */

'use strict';

const USAGE = [
  'World Builder views: browser check of chapter 104 acceptance criteria 1-10.',
  '',
  'usage: node tools/wb_views_browser_check.cjs <service url> [<width>x<height>] [--screenshots <dir>]',
  '',
  '  <service url>        a running World Builder service, for example http://127.0.0.1:8090',
  '                       (python -m uvicorn engine.world_builder.service:app --port 8090)',
  '  <width>x<height>     viewport in CSS pixels; default 1280x800. The chapter names',
  '                       1280x800 and 1024x768: run it once for each.',
  '  --screenshots <dir>  save a PNG of each step there',
  '',
  'Playwright must be resolvable by require("playwright"):',
  '  NODE_PATH=<dir holding node_modules/playwright> node tools/wb_views_browser_check.cjs <url> 1280x800',
  'or install it: npm i playwright && npx playwright install chromium',
  '',
  'The script discards the draft the service has open, opens the template',
  'prototype_v3_runtime_example, and leaves the service with no draft open.',
].join('\n');

// ---------------------------------------------------------------------------
// The numbers behind "can be read" and "uses the width" (chapter 104 gives
// the sentences; these make them checkable).
// ---------------------------------------------------------------------------
/** Smallest rendered font size, in CSS pixels, counted as readable. */
const MIN_TEXT_PX = 10;
/** Smallest text-to-background contrast ratio counted as readable. */
const MIN_CONTRAST = 3;
/** The content of a view "uses the width of the view" when it spans at least
 *  this share of it. The delivered side columns were 280 and 360 px wide. */
const WIDTH_SHARE = 0.6;
/** Chapter 104: narrower than this, World and Kits stack. */
const STACK_BELOW_PX = 1100;
/** The chapter binds readable graph labels at this viewport only. */
const GRAPH_LABEL_SIZE = { width: 1280, height: 800 };

const TEMPLATE = 'prototype_v3_runtime_example';
const PARTY = 'Alpha Prepaid Card';
/** The kit the check chooses and previews: it needs three new ids and one money fact. */
const KIT = 'kit_custodian_bank';
const VIEWS = ['World', 'Graph', 'Kits', 'Checks', 'Assistant', 'Draft'];

// Where the page keeps what the chapter names. A control the chapter names in
// words (a tab, Undo, Fit, Open fields...) is found by its role and name;
// these are the parts that have no name on the page.
const SEL = {
  app: '[data-testid="wb-app"]',
  chrome: '[data-testid="chrome"]',
  session: '[data-testid="session-status"]',
  badge: '[data-testid="valid-badge"]',
  banner: '[data-testid="draft-banner"]',
  view: (name) => `[data-testid="view-${name.toLowerCase()}"]`,
  worldList: '[data-testid="world-list"]',
  worldItem: '[data-testid="world-item"]',
  worldFields: '[data-testid="world-fields"]',
  fieldRow: '[data-testid="entity-field"]',
  fieldLabel: '[data-testid="entity-field-label"]',
  fieldValue: '[data-testid="entity-field-value"]',
  canvas: '.react-flow',
  camera: '.react-flow__viewport',
  node: '.react-flow__node',
  minimap: '[data-testid="graph-minimap"]',
  mark: '[data-testid="minimap-mark"]',
  minimapViewport: '[data-testid="minimap-viewport"]',
  diagnostic: '[data-testid="diagnostic-row"]',
  kitItem: '[data-testid="kit-item"]',
  kitForm: '[data-testid="kit-form"]',
  yaml: '[data-testid="yaml-input"]',
  normalized: '[data-testid="normalized-preview"]',
  exportRefusal: '[data-testid="export-refusal"]',
};

/** The selectors that are plain strings: what a function run in the page gets. */
const PSEL = Object.fromEntries(Object.entries(SEL).filter(([, v]) => typeof v === 'string'));

// ---------------------------------------------------------------------------
// Arguments and Playwright
// ---------------------------------------------------------------------------
function fail2(message) {
  process.stderr.write(`${message}\n\n${USAGE}\n`);
  process.exit(2);
}

const argv = process.argv.slice(2);
if (argv.includes('--help') || argv.includes('-h')) {
  process.stdout.write(`${USAGE}\n`);
  process.exit(0);
}
let baseUrl = null;
let size = { width: 1280, height: 800 };
let shotDir = null;
for (let i = 0; i < argv.length; i += 1) {
  const arg = argv[i];
  if (arg === '--screenshots') {
    shotDir = argv[i + 1];
    i += 1;
    if (!shotDir) fail2('--screenshots needs a directory.');
  } else if (/^\d+x\d+$/i.test(arg)) {
    const [w, h] = arg.toLowerCase().split('x').map(Number);
    size = { width: w, height: h };
  } else if (/^https?:\/\//.test(arg)) {
    baseUrl = arg.replace(/\/+$/, '');
  } else {
    fail2(`Unknown argument '${arg}'.`);
  }
}
if (!baseUrl) fail2('The URL of a running World Builder service is required.');

let chromium;
try {
  ({ chromium } = require('playwright'));
} catch (err) {
  fail2(
    'Playwright is not installed where this script can find it ' +
      `(require("playwright") failed: ${String(err && err.message).split('\n')[0]}).\n` +
      'Nothing was checked.',
  );
}

const fs = require('node:fs');
const path = require('node:path');

const SIZE_TAG = `${size.width}x${size.height}`;

// ---------------------------------------------------------------------------
// Results
// ---------------------------------------------------------------------------
const results = [];
let browserRef = null;

function record(status, id, criterion, title, detail) {
  results.push({ status, id, criterion, title, detail });
  const text = detail ? ` | ${detail}` : '';
  process.stdout.write(`${status.padEnd(4)} ${id.padEnd(6)} criterion ${criterion}: ${title}${text}\n`);
}

/**
 * Run one check. `fn` returns `{ ok, detail }`, or `{ info: true, detail }`
 * for a measurement that is not bound at this viewport size, or throws.
 */
async function check(id, criterion, title, fn) {
  try {
    const out = await fn();
    if (out && out.info) record('INFO', id, criterion, title, out.detail || '');
    else if (out && out.ok) record('PASS', id, criterion, title, out.detail || '');
    else record('FAIL', id, criterion, title, (out && out.detail) || 'the check returned no result');
  } catch (err) {
    const message = String((err && err.message) || err).split('\n')[0];
    record('FAIL', id, criterion, title, `could not be checked: ${message}`);
  }
}

// ---------------------------------------------------------------------------
// Service API (only to prepare a draft and to know what the page should show)
// ---------------------------------------------------------------------------
async function api(method, route, body) {
  const response = await fetch(`${baseUrl}${route}`, {
    method,
    headers: { 'content-type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let parsed = null;
  try {
    parsed = await response.json();
  } catch (err) {
    parsed = null;
  }
  return { status: response.status, body: parsed };
}

async function currentSession() {
  const answer = await api('GET', '/session/current');
  return answer.body && answer.body.session_id ? answer.body : null;
}

async function discardCurrentSession() {
  const current = await currentSession();
  if (!current) return false;
  await api('POST', `/session/${current.session_id}/close`, { on_dirty: 'discard' });
  return true;
}

// ---------------------------------------------------------------------------
// Measurements made inside the page
// ---------------------------------------------------------------------------
/* eslint-disable no-undef */
function installPageLibrary() {
  const W = {};

  W.rect = (el) => {
    const r = el.getBoundingClientRect();
    return { l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height };
  };

  /** The part of the element that is not cut away by a scrolling or clipping
   *  box around it: what the author sees of it. */
  W.visibleRect = (el) => {
    let { l, t, r, b } = W.rect(el);
    for (let e = el.parentElement; e && e.nodeType === 1; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (s.overflowX !== 'visible' || s.overflowY !== 'visible') {
        const c = e.getBoundingClientRect();
        l = Math.max(l, c.left);
        t = Math.max(t, c.top);
        r = Math.min(r, c.right);
        b = Math.min(b, c.bottom);
      }
    }
    return { l, t, r: Math.max(l, r), b: Math.max(t, b), w: Math.max(0, r - l), h: Math.max(0, b - t) };
  };

  /** Laid out, not hidden, not fully transparent. */
  W.shown = (el) => {
    if (!el || !el.isConnected) return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity) === 0) return false;
    }
    return true;
  };

  W.inside = (inner, outer, tol) => {
    const t = tol === undefined ? 1 : tol;
    return inner.l >= outer.l - t && inner.t >= outer.t - t && inner.r <= outer.r + t && inner.b <= outer.b + t;
  };

  W.viewportRect = () => ({ l: 0, t: 0, r: window.innerWidth, b: window.innerHeight, w: window.innerWidth, h: window.innerHeight });

  W.inViewport = (el) => W.inside(W.rect(el), W.viewportRect(), 1);

  /** Nothing else is painted over the middle of the element. */
  W.topmost = (el) => {
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2);
    if (!hit) return false;
    if (hit === el || el.contains(hit)) return true;
    return hit.contains(el) && getComputedStyle(el).pointerEvents === 'none';
  };

  /** Shown, wholly inside the window, and not covered. */
  W.reachable = (el) => W.shown(el) && W.inViewport(el) && W.topmost(el);

  /** The element that holds the first text of `el`. */
  W.textLeaf = (el) => {
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let n = walker.nextNode();
    while (n) {
      if (n.nodeValue && n.nodeValue.trim()) return n.parentElement;
      n = walker.nextNode();
    }
    return el;
  };

  /** The scale a transform gives the element (the zoom of the graph camera). */
  W.scaleOf = (el) => {
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      if (e.offsetWidth > 0 && getComputedStyle(e).display !== 'inline') {
        return e.getBoundingClientRect().width / e.offsetWidth;
      }
    }
    return 1;
  };

  /** The font size as drawn, in CSS pixels. */
  W.fontPx = (el) => {
    const leaf = W.textLeaf(el);
    return parseFloat(getComputedStyle(leaf).fontSize) * W.scaleOf(leaf);
  };

  /** Text cut off by its own box or by a box around it (up to `stop`). */
  W.truncated = (el, stop) => {
    const leaf = W.textLeaf(el);
    for (let e = leaf; e && e.nodeType === 1 && e !== stop; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (s.display === 'inline') continue;
      const cuts = s.overflowX === 'hidden' || s.overflowX === 'clip' || s.textOverflow === 'ellipsis';
      if (cuts && e.scrollWidth > e.clientWidth + 1) return true;
      if (e === el) break;
    }
    return false;
  };

  const parseColour = (text) => {
    const m = /rgba?\(([^)]+)\)/.exec(text || '');
    if (!m) return null;
    const p = m[1].split(/[,\s/]+/).filter(Boolean).map(Number);
    if (p.length < 3 || p.some((v) => Number.isNaN(v))) return null;
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
  };
  W.parseColour = parseColour;

  const over = (top, under) => ({
    r: top.r * top.a + under.r * (1 - top.a),
    g: top.g * top.a + under.g * (1 - top.a),
    b: top.b * top.a + under.b * (1 - top.a),
    a: 1,
  });

  /** The colour painted behind the element: its own and its ancestors'
   *  backgrounds, composited. Null when one of them is not a plain colour. */
  W.backgroundOf = (el) => {
    const layers = [];
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (s.backgroundImage && s.backgroundImage !== 'none') return null;
      const c = parseColour(s.backgroundColor);
      if (!c) return null;
      if (c.a > 0) layers.push(c);
      if (c.a >= 1) break;
    }
    let colour = { r: 255, g: 255, b: 255, a: 1 };
    for (let i = layers.length - 1; i >= 0; i -= 1) colour = over(layers[i], colour);
    return colour;
  };

  const luminance = (c) => {
    const f = (v) => {
      const x = v / 255;
      return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
    };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
  };
  W.luminance = luminance;

  /** Contrast ratio of the text of `el` against what is behind it, or null
   *  when it cannot be computed from plain colours. */
  W.contrast = (el) => {
    const leaf = W.textLeaf(el);
    const fg = parseColour(getComputedStyle(leaf).color);
    const bg = W.backgroundOf(leaf);
    if (!fg || !bg) return null;
    const a = luminance(over(fg, bg));
    const b = luminance(bg);
    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  };

  /** Everything "can be read" means here, for one piece of text. */
  W.readability = (el, minPx, minContrast, stop) => {
    const problems = [];
    const text = (el.textContent || '').trim();
    const r = W.rect(el);
    const px = W.fontPx(el);
    if (!W.shown(el)) problems.push('not shown');
    if (px < minPx - 0.01) problems.push(`font ${px.toFixed(1)}px`);
    if (W.truncated(el, stop)) problems.push('text cut off');
    if (r.l < -1 || r.r > window.innerWidth + 1) problems.push('outside the window sideways');
    const contrast = W.contrast(el);
    if (contrast !== null && contrast < minContrast) problems.push(`contrast ${contrast.toFixed(2)}`);
    return { text: text.slice(0, 40), px, contrast, problems };
  };

  W.describe = (el) => {
    const id = el.getAttribute('data-testid');
    const cls = typeof el.className === 'string' && el.className ? `.${el.className.split(/\s+/)[0]}` : '';
    return `${el.tagName.toLowerCase()}${id ? `[${id}]` : cls}`;
  };

  /** The largest number of panes laid side by side at any level under
   *  `root` (a pane: at least 120 px wide and 200 px tall). */
  W.sideBySide = (root) => {
    let best = { count: 1, where: W.describe(root), widths: [] };
    const visit = (el, depth) => {
      const kids = Array.from(el.children).filter((k) => {
        if (!W.shown(k)) return false;
        const r = k.getBoundingClientRect();
        return r.width >= 120 && r.height >= 200;
      });
      kids.sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);
      const chain = [];
      for (const k of kids) {
        const r = k.getBoundingClientRect();
        const last = chain[chain.length - 1];
        if (!last) {
          chain.push(r);
        } else {
          const overlap = Math.min(last.bottom, r.bottom) - Math.max(last.top, r.top);
          if (r.left >= last.right - 2 && overlap > 100) chain.push(r);
        }
      }
      if (chain.length > best.count) {
        best = { count: chain.length, where: W.describe(el), widths: chain.map((r) => Math.round(r.width)) };
      }
      if (depth < 3) kids.forEach((k) => visit(k, depth + 1));
    };
    visit(root, 0);
    return best;
  };

  /** Column tracks of a grid container (0 when it is not a grid). */
  W.gridColumns = (el) => {
    const s = getComputedStyle(el);
    if (s.display !== 'grid' && s.display !== 'inline-grid') return 0;
    const tracks = s.gridTemplateColumns;
    if (!tracks || tracks === 'none') return 1;
    return tracks.split(/\s+/).filter((t) => /^[\d.]+px$/.test(t) && parseFloat(t) > 0).length;
  };

  /** The sideways span of the content of `root`: text and controls. */
  W.contentSpan = (root) => {
    let left = Infinity;
    let right = -Infinity;
    const take = (el) => {
      const r = el.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0) return;
      left = Math.min(left, r.left);
      right = Math.max(right, r.right);
    };
    root.querySelectorAll('input, select, textarea, button, pre, li, p, h1, h2, h3, label, dt, dd, td').forEach((el) => {
      if (W.shown(el)) take(el);
    });
    if (left === Infinity) return { l: 0, r: 0, w: 0 };
    return { l: left, r: right, w: right - left };
  };

  /** Scroll everything that scrolls, inside `root` and the page, to its end
   *  (`toEnd`) or back to the start. */
  W.scrollAll = (root, toEnd) => {
    const targets = [document.scrollingElement || document.documentElement];
    (root || document.body).querySelectorAll('*').forEach((el) => {
      if (el.scrollHeight > el.clientHeight + 4) {
        const oy = getComputedStyle(el).overflowY;
        if (oy === 'auto' || oy === 'scroll') targets.push(el);
      }
    });
    targets.forEach((el) => {
      el.scrollTop = toEnd ? el.scrollHeight : 0;
    });
    return targets.length;
  };

  W.buttonNamed = (name) =>
    Array.from(document.querySelectorAll('button')).find((b) => (b.textContent || '').trim() === name) || null;

  /** The state of the graph: canvas, camera, nodes, minimap. */
  W.graph = (sel) => {
    const canvasEl = document.querySelector(sel.canvas);
    if (!canvasEl) return null;
    const cameraEl = document.querySelector(sel.camera);
    const canvas = W.rect(canvasEl);
    const look = (el) => {
      const s = getComputedStyle(el);
      return [s.boxShadow, s.outlineStyle, s.outlineWidth, s.outlineColor, s.borderTopWidth, s.borderTopColor, s.backgroundColor].join('|');
    };
    const looks = new Map();
    document.querySelectorAll(sel.node).forEach((el) => {
      const key = look(el);
      looks.set(key, (looks.get(key) || 0) + 1);
    });
    const nodes = Array.from(document.querySelectorAll(sel.node)).map((el) => {
      const r = W.rect(el);
      const leaf = W.textLeaf(el);
      const lr = W.rect(leaf);
      const hit = document.elementFromPoint((lr.l + lr.r) / 2, (lr.t + lr.b) / 2);
      const s = getComputedStyle(el);
      return {
        id: el.getAttribute('data-id') || '',
        label: (el.textContent || '').trim(),
        rect: r,
        inView: W.inside(r, canvas, 0.5),
        outOfView: r.r <= canvas.l || r.l >= canvas.r || r.b <= canvas.t || r.t >= canvas.b,
        fontPx: W.fontPx(el),
        truncated: W.truncated(el, canvasEl),
        uncovered: !!hit && (hit === el || el.contains(hit)),
        opacity: parseFloat(s.opacity),
        marked: looks.get(look(el)) === 1,
        colour: s.borderTopColor,
      };
    });
    const mapEl = document.querySelector(sel.minimap);
    let minimap = null;
    if (mapEl) {
      const rectEl = mapEl.querySelector(sel.minimapViewport);
      minimap = {
        rect: W.rect(mapEl),
        shown: W.shown(mapEl),
        background: W.backgroundOf(mapEl),
        viewport: rectEl
          ? {
              rect: W.rect(rectEl),
              shown: W.shown(rectEl),
              stroke: getComputedStyle(rectEl).stroke,
              fill: getComputedStyle(rectEl).fill,
            }
          : null,
        marks: Array.from(mapEl.querySelectorAll(sel.mark)).map((el) => ({
          id: el.getAttribute('data-node-id') || '',
          rect: W.rect(el),
          shown: W.shown(el),
          fill: getComputedStyle(el).fill,
          opacity: parseFloat(getComputedStyle(el).opacity) * parseFloat(getComputedStyle(el).fillOpacity || '1'),
        })),
      };
    }
    return {
      canvas,
      camera: cameraEl ? getComputedStyle(cameraEl).transform : '',
      nodes,
      minimap,
    };
  };

  window.__wb = W;
}
/* eslint-enable no-undef */

// ---------------------------------------------------------------------------
// Small helpers over a rect {l, t, r, b, w, h}
// ---------------------------------------------------------------------------
const inside = (inner, outer, tol = 1) =>
  inner.l >= outer.l - tol && inner.t >= outer.t - tol && inner.r <= outer.r + tol && inner.b <= outer.b + tol;
const centre = (r) => ({ x: (r.l + r.r) / 2, y: (r.t + r.b) / 2 });
const pointIn = (p, r, tol = 0) => p.x >= r.l - tol && p.x <= r.r + tol && p.y >= r.t - tol && p.y <= r.b + tol;
const fmt = (r) => `[${Math.round(r.l)},${Math.round(r.t)} ${Math.round(r.w)}x${Math.round(r.h)}]`;
const cameraZoom = (transform) => {
  const m = /matrix\(([^)]+)\)/.exec(transform || '');
  return m ? Number(m[1].split(',')[0]) : null;
};
const colourDistance = (a, b) => Math.abs(a[0] - b[0]) + Math.abs(a[1] - b[1]) + Math.abs(a[2] - b[2]);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// ---------------------------------------------------------------------------
// The run
// ---------------------------------------------------------------------------
async function main() {
  try {
    const health = await fetch(`${baseUrl}/health`);
    if (!health.ok) throw new Error(`GET /health answered ${health.status}`);
  } catch (err) {
    fail2(`No World Builder service answers at ${baseUrl} (${String(err.message || err)}). Nothing was checked.`);
  }

  if (shotDir) fs.mkdirSync(shotDir, { recursive: true });

  const browser = await chromium.launch();
  browserRef = browser;
  const context = await browser.newContext({ viewport: size, deviceScaleFactor: 1, acceptDownloads: true });
  await context.addInitScript(installPageLibrary);
  const page = await context.newPage();
  page.setDefaultTimeout(10000);
  const pageErrors = [];
  page.on('pageerror', (err) => pageErrors.push(String(err.message || err).split('\n')[0]));
  // A second page decodes screenshots (pixels of the minimap).
  const decoder = await context.newPage();
  await decoder.goto('about:blank');

  const shot = async (name) => {
    if (!shotDir) return;
    await page.screenshot({ path: path.join(shotDir, `${SIZE_TAG}-${name}.png`) }).catch(() => {});
  };

  /** RGB of the screen at points of the page (CSS pixels). */
  const pixelsAt = async (points) => {
    const png = await page.screenshot({ type: 'png' });
    return decoder.evaluate(
      async ({ data, pts }) => {
        const image = new Image();
        image.src = `data:image/png;base64,${data}`;
        await image.decode();
        const canvas = document.createElement('canvas');
        canvas.width = image.width;
        canvas.height = image.height;
        const ctx = canvas.getContext('2d');
        ctx.drawImage(image, 0, 0);
        return pts.map((p) => {
          const x = Math.min(image.width - 1, Math.max(0, Math.round(p.x)));
          const y = Math.min(image.height - 1, Math.max(0, Math.round(p.y)));
          const d = ctx.getImageData(x, y, 1, 1).data;
          return [d[0], d[1], d[2]];
        });
      },
      { data: png.toString('base64'), pts: points },
    );
  };

  const tab = (name) => page.getByRole('tab', { name: new RegExp(`^${name}`) });
  const button = (name) => page.getByRole('button', { name, exact: true });
  const openViewName = async () => {
    const selected = page.locator('[role="tab"][aria-selected="true"]');
    if ((await selected.count()) !== 1) return null;
    return ((await selected.innerText()) || '').replace(/[\s\d]+$/, '').trim();
  };
  const openView = async (name) => {
    await tab(name).click();
    await page.waitForFunction(
      (n) => {
        const t = document.querySelector('[role="tab"][aria-selected="true"]');
        return !!t && (t.textContent || '').trim().startsWith(n);
      },
      name,
      { timeout: 5000 },
    );
    await sleep(350);
  };
  const graphState = async () => page.evaluate((sel) => window.__wb.graph(sel), PSEL);
  /** The text Graph shows outside its canvas: the toolbar and what it says of the selection. */
  const textBesideCanvas = async () =>
    page.evaluate(
      ({ view, canvas }) => {
        const root = document.querySelector(view);
        if (!root) return '';
        const parts = [];
        const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
        let n = walker.nextNode();
        while (n) {
          const el = n.parentElement;
          if (el && !el.closest(canvas) && window.__wb.shown(el) && n.nodeValue.trim()) parts.push(n.nodeValue.trim());
          n = walker.nextNode();
        }
        return parts.join(' | ');
      },
      { view: SEL.view('Graph'), canvas: SEL.canvas },
    );
  /** Does Graph name this node as its selection (label and id, outside the canvas)? */
  const graphNamesSelection = async (node) => {
    const text = await textBesideCanvas();
    return text.includes(node.label) && text.includes(node.id.split('/').pop());
  };
  /** The graph, once its camera has stopped moving. */
  const settledGraph = async () => {
    let before = await graphState();
    for (let i = 0; i < 20; i += 1) {
      await sleep(200);
      const now = await graphState();
      if (now && before && now.camera === before.camera && now.nodes.length === before.nodes.length) return now;
      before = now;
    }
    return before;
  };
  const openMenu = async () => {
    const items = page.locator('[data-testid="chrome-menu-items"]');
    if (await items.count()) return;
    await page.getByRole('button', { name: /^Menu/ }).click();
    await items.waitFor({ timeout: 3000 });
  };
  const setMode = async (mode) => {
    await openMenu();
    await button(mode).click();
    await sleep(300);
  };

  // --- prepare: no draft, then the default world through the page ----------
  await discardCurrentSession();
  await page.goto(`${baseUrl}/`);
  await page.waitForSelector(SEL.chrome, { timeout: 15000 });
  await sleep(600);

  await check('c1.0', 1, `the default world (template ${TEMPLATE}) opens as a draft through the menu of the bar`, async () => {
    await openMenu();
    await page.locator('[data-testid="chrome-menu-items"]').getByRole('combobox', { name: 'Open a template' }).selectOption(TEMPLATE);
    await page.waitForSelector(SEL.session, { timeout: 15000 });
    await sleep(900);
    const current = await currentSession();
    const ok = !!current && current.source && current.source.template === TEMPLATE;
    return { ok, detail: ok ? `session ${current.session_id}` : 'the service has no draft of that template open' };
  });
  const opened = await currentSession();
  if (results.some((r) => r.status === 'FAIL') || !opened) {
    // Every other check reads the default world: without it they would say nothing.
    await discardCurrentSession().catch(() => {});
    await browser.close();
    process.stdout.write('\nThe default world could not be opened on the page, so nothing else was checked.\n');
    process.stdout.write(`RESULT ${SIZE_TAG}: 0 PASS, 1 FAIL, 0 INFO\n`);
    process.exit(1);
  }
  const worldGraph = (opened && opened.analysis && opened.analysis.graph) || { nodes: [], edges: [] };
  const neighbours = new Map();
  worldGraph.edges.forEach((e) => {
    if (!neighbours.has(e.source)) neighbours.set(e.source, new Set());
    if (!neighbours.has(e.target)) neighbours.set(e.target, new Set());
    neighbours.get(e.source).add(e.target);
    neighbours.get(e.target).add(e.source);
  });
  const partyNode = worldGraph.nodes.find((n) => n.label === PARTY) || null;
  await shot('01-opened');

  // =========================================================================
  // Criterion 1
  // =========================================================================
  await check('c1.1', 1, 'the page shows the six views World, Graph, Kits, Checks, Assistant and Draft', async () => {
    const names = await page
      .locator('[role="tab"]')
      .evaluateAll((els) => els.filter((e) => window.__wb.shown(e)).map((e) => (e.textContent || '').replace(/[\s\d]+$/, '').trim()));
    const ok = names.length === 6 && VIEWS.every((v) => names.includes(v));
    return { ok, detail: `tabs shown: ${names.join(', ') || 'none'}` };
  });

  await check('c1.2', 1, 'World is the view that opens', async () => {
    const name = await openViewName();
    const panel = await page.locator(SEL.view('World')).count();
    const others = [];
    for (const v of VIEWS.filter((x) => x !== 'World')) {
      if (await page.locator(SEL.view(v)).count()) others.push(v);
    }
    const ok = name === 'World' && panel === 1 && others.length === 0;
    return { ok, detail: `open view: ${name}; other views in the page: ${others.join(', ') || 'none'}` };
  });

  // The first time Graph opens: the opening camera (criteria 3 and 4).
  let opening = null;
  await check('c1.3', 1, 'the graph is on Graph', async () => {
    await openView('Graph');
    opening = await settledGraph();
    await shot('02-graph-opening');
    const ok = !!opening && opening.nodes.length > 0 && opening.nodes.length === worldGraph.nodes.length;
    return {
      ok,
      detail: opening
        ? `${opening.nodes.length} nodes drawn, the world has ${worldGraph.nodes.length}`
        : 'no graph canvas on Graph',
    };
  });

  // =========================================================================
  // Criterion 3 (opening camera) and criterion 4 (minimap), before anything
  // moves the camera
  // =========================================================================
  const canvasFills = (g) => {
    const vw = size.width;
    const wide = g.canvas.w >= vw - 2;
    const toBottom = g.canvas.b >= size.height - 2 && g.canvas.b <= size.height + 1;
    return { ok: wide && toBottom && g.canvas.h >= 300, detail: `canvas ${fmt(g.canvas)} in a ${SIZE_TAG} window` };
  };

  await check('c3.1', 3, 'Graph fills the view: the canvas takes the full width and reaches the bottom of the window', async () => {
    if (!opening) throw new Error('no graph canvas');
    const fill = canvasFills(opening);
    const columns = await page.evaluate((s) => window.__wb.sideBySide(document.querySelector(s)), SEL.view('Graph'));
    return { ok: fill.ok && columns.count === 1, detail: `${fill.detail}; panes side by side on Graph: ${columns.count}` };
  });

  const bindsLabels = size.width === GRAPH_LABEL_SIZE.width && size.height === GRAPH_LABEL_SIZE.height;
  await check(
    'c3.2',
    3,
    `opening Graph on the default world leaves the labels of the nodes in the current neighborhood readable (bound at ${GRAPH_LABEL_SIZE.width}x${GRAPH_LABEL_SIZE.height})`,
    async () => {
      if (!opening) throw new Error('no graph canvas');
      const inView = opening.nodes.filter((n) => n.inView);
      const readable = (n) => n.fontPx >= MIN_TEXT_PX - 0.01 && !n.truncated && n.uncovered && n.opacity >= 0.9;
      const good = inView.filter(readable);
      // A neighborhood: a node and at least one node it is connected to.
      const pairs = [];
      good.forEach((a) => {
        good.forEach((b) => {
          if (a.id < b.id && neighbours.has(a.id) && neighbours.get(a.id).has(b.id)) pairs.push(`${a.label} - ${b.label}`);
        });
      });
      const small = inView.filter((n) => n.fontPx < MIN_TEXT_PX - 0.01);
      const covered = inView.filter((n) => !n.uncovered).map((n) => n.label);
      const ok = pairs.length > 0 && small.length === 0;
      const detail =
        `camera ${opening.camera}; ${inView.length} of ${opening.nodes.length} nodes wholly in view, ` +
        `label font ${inView.length ? Math.min(...inView.map((n) => n.fontPx)).toFixed(1) : '-'}px (floor ${MIN_TEXT_PX}px); ` +
        `connected readable pairs: ${pairs.slice(0, 3).join('; ') || 'none'}` +
        (covered.length ? `; in view but under another element: ${covered.join(', ')}` : '');
      if (!bindsLabels && !ok) return { info: true, detail };
      return { ok, detail };
    },
  );

  await check('c3.3', 3, 'Fit remains available on Graph', async () => {
    const fit = button('Fit');
    const ok = (await fit.count()) === 1 && (await fit.isVisible()) && (await fit.isEnabled());
    const reach = ok ? await fit.evaluate((el) => window.__wb.reachable(el)) : false;
    return { ok: ok && reach, detail: ok ? `Fit button shown, enabled, ${reach ? 'in the window' : 'NOT in the window'}` : 'no enabled Fit button' };
  });

  const outsideAtOpening = opening ? opening.nodes.filter((n) => n.outOfView) : [];
  await check('c3.4', 3, 'the opening camera is not Fit: part of the world lies outside the canvas when Graph opens', async () => {
    if (!opening) throw new Error('no graph canvas');
    const ok = outsideAtOpening.length > 0;
    return {
      ok,
      detail: `${outsideAtOpening.length} of ${opening.nodes.length} nodes wholly outside the canvas at opening, zoom ${cameraZoom(opening.camera)}`,
    };
  });

  // ---- minimap at the opening camera --------------------------------------
  const minimapBackgrounds = async (g) => {
    // Points of the map that lie in no mark and away from the border of the
    // viewport rectangle: inside it, and outside it.
    const map = g.minimap;
    const vp = map.viewport ? map.viewport.rect : null;
    const insidePts = [];
    const outsidePts = [];
    for (let ix = 1; ix < 20; ix += 1) {
      for (let iy = 1; iy < 15; iy += 1) {
        const p = { x: map.rect.l + (map.rect.w * ix) / 20, y: map.rect.t + (map.rect.h * iy) / 15 };
        if (map.marks.some((m) => pointIn(p, m.rect, 2))) continue;
        if (vp && pointIn(p, vp, 3) && !pointIn(p, { l: vp.l + 3, t: vp.t + 3, r: vp.r - 3, b: vp.b - 3 })) continue;
        if (vp && pointIn(p, vp)) insidePts.push(p);
        else outsidePts.push(p);
      }
    }
    const median = (rows) => {
      if (!rows.length) return null;
      return [0, 1, 2].map((c) => rows.map((r) => r[c]).sort((a, b) => a - b)[Math.floor(rows.length / 2)]);
    };
    const colours = await pixelsAt([...insidePts, ...outsidePts]);
    return {
      inside: median(colours.slice(0, insidePts.length)),
      outside: median(colours.slice(insidePts.length)),
    };
  };
  /** For each mark: is it painted (differs from the background around it)? */
  const paintedMarks = async (g) => {
    const map = g.minimap;
    const bg = await minimapBackgrounds(g);
    const vp = map.viewport ? map.viewport.rect : null;
    const colours = await pixelsAt(map.marks.map((m) => centre(m.rect)));
    return map.marks.map((m, i) => {
      const inRect = !!vp && pointIn(centre(m.rect), vp);
      const reference = (inRect ? bg.inside : bg.outside) || bg.inside || bg.outside;
      const distance = reference ? colourDistance(colours[i], reference) : 0;
      return { id: m.id, inRect, colour: colours[i], distance, painted: distance >= 40 };
    });
  };

  await check('c4.1', 4, 'Graph shows a minimap, inside the canvas, in the dark theme', async () => {
    if (!opening || !opening.minimap) return { ok: false, detail: 'no minimap on Graph' };
    const map = opening.minimap;
    const within = inside(map.rect, opening.canvas, 1) && inside(map.rect, { l: 0, t: 0, r: size.width, b: size.height }, 1);
    const lum = map.background ? (0.2126 * map.background.r + 0.7152 * map.background.g + 0.0722 * map.background.b) / 255 : null;
    const dark = lum !== null && lum < 0.25;
    return {
      ok: map.shown && within && dark,
      detail: `minimap ${fmt(map.rect)}, ${within ? 'inside' : 'NOT inside'} the canvas, background ${
        map.background ? `rgb(${Math.round(map.background.r)},${Math.round(map.background.g)},${Math.round(map.background.b)})` : 'unknown'
      }`,
    };
  });

  await check('c4.2', 4, 'the minimap draws one mark for every node of the graph shown', async () => {
    if (!opening || !opening.minimap) return { ok: false, detail: 'no minimap on Graph' };
    const marks = opening.minimap.marks;
    const nodeIds = opening.nodes.map((n) => n.id).sort();
    const markIds = marks.map((m) => m.id).sort();
    const same = nodeIds.length === markIds.length && nodeIds.every((id, i) => id === markIds[i]);
    const hidden = marks.filter((m) => !m.shown || m.rect.w <= 0 || m.rect.h <= 0 || !inside(m.rect, opening.minimap.rect, 1));
    return {
      ok: same && hidden.length === 0 && marks.length > 0,
      detail: `${marks.length} marks for ${opening.nodes.length} nodes; ${same ? 'same ids' : 'ids differ'}; marks not drawn inside the map: ${hidden.length}`,
    };
  });

  await check('c4.3', 4, 'the minimap shows a mark for a node that is outside the viewport', async () => {
    if (!opening || !opening.minimap) return { ok: false, detail: 'no minimap on Graph' };
    if (!outsideAtOpening.length) return { ok: false, detail: 'no node is outside the viewport at opening, so nothing shows the rule' };
    const painted = await paintedMarks(opening);
    const vp = opening.minimap.viewport ? opening.minimap.viewport.rect : null;
    const bad = [];
    outsideAtOpening.forEach((n) => {
      const mark = opening.minimap.marks.find((m) => m.id === n.id);
      const paint = painted.find((p) => p.id === n.id);
      if (!mark) bad.push(`${n.label}: no mark`);
      else if (!paint || !paint.painted) bad.push(`${n.label}: mark not visible (pixel ${paint ? paint.colour : '?'})`);
      else if (vp && pointIn(centre(mark.rect), vp)) bad.push(`${n.label}: mark drawn inside the viewport rectangle`);
    });
    return {
      ok: bad.length === 0,
      detail: `${outsideAtOpening.length} nodes outside the viewport, ${outsideAtOpening.length - bad.length} with a visible mark outside the rectangle` + (bad.length ? `; ${bad.slice(0, 3).join('; ')}` : ''),
    };
  });

  await check('c4.4', 4, 'the minimap draws a rectangle for the viewport, and it is the part of the graph in view', async () => {
    if (!opening || !opening.minimap) return { ok: false, detail: 'no minimap on Graph' };
    const vp = opening.minimap.viewport;
    if (!vp || !vp.shown) return { ok: false, detail: 'no viewport rectangle drawn' };
    const within = inside(vp.rect, opening.minimap.rect, 1.5);
    // Its border is painted: a pixel on its left edge differs from one well outside it.
    const bg = await minimapBackgrounds(opening);
    const midY = (vp.rect.t + vp.rect.b) / 2;
    const edge = await pixelsAt([-1, 0, 1].map((dx) => ({ x: vp.rect.l + dx, y: midY })));
    const drawn = bg.outside ? Math.max(...edge.map((c) => colourDistance(c, bg.outside))) >= 30 : true;
    const wrong = [];
    opening.nodes.forEach((n) => {
      const mark = opening.minimap.marks.find((m) => m.id === n.id);
      if (!mark) return;
      const c = centre(mark.rect);
      if (n.inView && !pointIn(c, vp.rect, 1.5)) wrong.push(`${n.label} in view, mark outside`);
      if (n.outOfView && pointIn(c, vp.rect, -1.5)) wrong.push(`${n.label} out of view, mark inside`);
    });
    return {
      ok: within && drawn && wrong.length === 0,
      detail: `rectangle ${fmt(vp.rect)} in map ${fmt(opening.minimap.rect)}, border ${drawn ? 'painted' : 'NOT painted'}` + (wrong.length ? `; ${wrong.slice(0, 3).join('; ')}` : '; marks of the nodes in view lie inside it, the others outside'),
    };
  });

  await check('c4.5', 4, 'each mark uses the kind color the canvas gives that node', async () => {
    if (!opening || !opening.minimap) return { ok: false, detail: 'no minimap on Graph' };
    const differ = [];
    opening.nodes.forEach((n) => {
      const mark = opening.minimap.marks.find((m) => m.id === n.id);
      if (mark && mark.fill !== n.colour) differ.push(`${n.label}: mark ${mark.fill}, node ${n.colour}`);
    });
    const colours = new Set(opening.minimap.marks.map((m) => m.fill));
    return { ok: differ.length === 0 && colours.size > 1, detail: `${colours.size} mark colors` + (differ.length ? `; ${differ.slice(0, 2).join('; ')}` : ', each equal to its node border color') };
  });

  await check('c4.6', 4, 'clicking the minimap moves the viewport (to the place clicked)', async () => {
    if (!opening || !opening.minimap) return { ok: false, detail: 'no minimap on Graph' };
    const target = outsideAtOpening[0];
    if (!target) return { ok: false, detail: 'no node outside the viewport to click towards' };
    const mark = opening.minimap.marks.find((m) => m.id === target.id);
    if (!mark) return { ok: false, detail: `no mark for ${target.label}` };
    const c = centre(mark.rect);
    await page.mouse.click(c.x, c.y);
    const after = await settledGraph();
    await shot('03-after-minimap-click');
    const moved = after.camera !== opening.camera;
    const node = after.nodes.find((n) => n.id === target.id);
    const arrived = !!node && pointIn(centre(node.rect), after.canvas);
    const zoomKept = cameraZoom(after.camera) === cameraZoom(opening.camera);
    return {
      ok: moved && arrived,
      detail: `clicked the mark of ${target.label}: camera ${opening.camera} -> ${after.camera}; that node is ${arrived ? 'now in the canvas' : 'still outside'}; zoom ${zoomKept ? 'kept' : 'changed'}`,
    };
  });

  await check('c4.7', 4, 'dragging on the minimap moves the viewport', async () => {
    const before = await settledGraph();
    if (!before || !before.minimap) return { ok: false, detail: 'no minimap on Graph' };
    const map = before.minimap.rect;
    const from = { x: map.l + map.w * 0.5, y: map.t + map.h * 0.5 };
    await page.mouse.move(from.x, from.y);
    await page.mouse.down();
    await page.mouse.move(from.x - 15, from.y, { steps: 3 });
    const during = await graphState();
    await page.mouse.move(from.x - 40, from.y, { steps: 5 });
    await page.mouse.up();
    const after = await settledGraph();
    const ok = during.camera !== before.camera && after.camera !== during.camera;
    return { ok, detail: `camera ${before.camera} -> ${during.camera} -> ${after.camera}` };
  });

  // =========================================================================
  // Criterion 5: Find a node
  // =========================================================================
  // What the page shows when the name is typed and nothing else is pressed.
  let typedOnly = null;
  await check('c5.1', 5, 'Find a node moves the viewport so the matching node is inside the view', async () => {
    const findBox = page.getByPlaceholder(/find a node/i);
    if ((await findBox.count()) !== 1) return { ok: false, detail: 'no "Find a node" field on Graph' };
    const lines = [];
    let allOk = true;
    for (let round = 0; round < 2; round += 1) {
      const before = await settledGraph();
      const labels = before.nodes.map((n) => n.label);
      // A node wholly outside the view whose label no other node shares:
      // the farthest one to the left, then the farthest one to the right.
      const candidates = before.nodes
        .filter((n) => n.outOfView && labels.filter((l) => l.includes(n.label)).length === 1)
        .sort((a, b) => (round === 0 ? a.rect.l - b.rect.l : b.rect.l - a.rect.l));
      const target = candidates[0];
      if (!target) {
        lines.push('no node outside the view to look for');
        allOk = false;
        break;
      }
      await findBox.fill(target.label);
      let how = 'typing the name';
      // The page waits for the typed text to rest before it moves the view.
      await sleep(600);
      let after = await settledGraph();
      let node = after.nodes.find((n) => n.id === target.id);
      if (round === 0) {
        typedOnly = {
          label: target.label,
          matchInView: !!node && node.inView,
          cameraMoved: after.camera !== before.camera,
          fadedOthers: after.nodes.filter((n) => n.id !== target.id && n.opacity < 0.9).length,
          others: after.nodes.length - 1,
        };
      }
      if (!node || !node.inView) {
        await findBox.press('Enter');
        how = 'typing the name and Enter';
        after = await settledGraph();
        node = after.nodes.find((n) => n.id === target.id);
      }
      if (!node || !node.inView) {
        const match = page.locator('[data-testid="find-match"]').first();
        if (await match.count()) {
          await match.click();
          how = 'typing the name and picking the match';
          after = await settledGraph();
          node = after.nodes.find((n) => n.id === target.id);
        }
      }
      const ok = !!node && node.inView && node.opacity >= 0.9 && node.fontPx >= MIN_TEXT_PX - 0.01;
      allOk = allOk && ok;
      lines.push(
        `${target.label} (was at ${fmt(target.rect)}, outside): ${ok ? `inside the view at ${fmt(node.rect)} after ${how}` : `NOT inside the view after typing, Enter and picking the match (${node ? fmt(node.rect) : 'node gone'})`}`,
      );
      if (round === 0) await shot('04-after-find');
    }
    await findBox.fill('');
    await sleep(300);
    return { ok: allOk, detail: lines.join('; ') };
  });

  await check('c5.2', 5, 'with the name only typed and nothing pressed, the match is not left off screen with the other nodes faded (chapter 104, Graph: that "does not meet this rule")', async () => {
    if (!typedOnly) throw new Error('Find a node could not be tried');
    const detail = `"${typedOnly.label}" typed, nothing pressed: camera ${typedOnly.cameraMoved ? 'moved' : 'did not move'}, the match is ${typedOnly.matchInView ? 'inside' : 'outside'} the view, ${typedOnly.fadedOthers} of ${typedOnly.others} other nodes faded`;
    return { ok: typedOnly.matchInView, detail };
  });

  // =========================================================================
  // Criterion 6: Graph -> Open fields -> World -> Show on graph -> Graph
  // =========================================================================
  await check('c6.1', 6, `selecting ${PARTY} on Graph shows its id, kind and label on Graph`, async () => {
    if (!partyNode) throw new Error(`the world has no node labelled ${PARTY}`);
    // Bring the node into view without selecting it: through the minimap, and
    // only if that fails through Find a node.
    let g = await settledGraph();
    let node = g.nodes.find((n) => n.id === partyNode.id);
    if (node && !node.inView && g.minimap) {
      const mark = g.minimap.marks.find((m) => m.id === partyNode.id);
      if (mark) await page.mouse.click(centre(mark.rect).x, centre(mark.rect).y);
      g = await settledGraph();
      node = g.nodes.find((n) => n.id === partyNode.id);
    }
    if (!node || !node.inView) {
      const findBox = page.getByPlaceholder(/find a node/i);
      await findBox.fill(PARTY);
      await findBox.press('Enter');
      await settledGraph();
      await findBox.fill('');
      await sleep(300);
    }
    // Something else is the selection before the press.
    if ((await textBesideCanvas()).includes(PARTY)) {
      const other = (await settledGraph()).nodes.find((n) => n.inView && n.uncovered && n.label !== PARTY);
      if (other) await page.mouse.click(centre(other.rect).x, centre(other.rect).y);
      await sleep(400);
    }
    const before = await textBesideCanvas();
    await page.locator(SEL.node, { hasText: PARTY }).first().click();
    await sleep(500);
    await shot('04b-node-selected');
    const text = await textBesideCanvas();
    const idPart = partyNode.id.split('/').pop();
    const hasLabel = text.includes(PARTY);
    const rest = text.split(partyNode.id).join(' ').split(PARTY).join(' ');
    const hasKind = new RegExp(`\\b${partyNode.kind}\\b`, 'i').test(rest);
    const hasId = text.includes(idPart);
    const newlyShown = !before.includes(PARTY);
    return {
      ok: hasLabel && hasKind && hasId && newlyShown,
      detail: `beside the canvas Graph shows, after the press and not before it, label: ${hasLabel && newlyShown}, kind "${partyNode.kind}": ${hasKind}, id "${idPart}": ${hasId}`,
    };
  });

  await check('c6.2', 6, `Open fields shows the labeled fields of ${PARTY} in World`, async () => {
    const open = button('Open fields');
    if ((await open.count()) !== 1) return { ok: false, detail: 'no Open fields control on Graph' };
    await open.click();
    await sleep(900);
    await shot('05-open-fields');
    const name = await openViewName();
    const fields = page.locator(SEL.worldFields);
    if (name !== 'World' || !(await fields.count())) return { ok: false, detail: `open view after Open fields: ${name}` };
    const text = await fields.innerText();
    const rows = await fields.locator(SEL.fieldRow).count();
    const ok = text.includes(PARTY) && rows >= 3;
    return { ok, detail: `World is open; the fields name ${PARTY}: ${text.includes(PARTY)}; labeled fields: ${rows}` };
  });

  await check('c6.3', 6, `Show on graph from those fields returns to Graph with ${PARTY} selected`, async () => {
    const show = page.locator(SEL.worldFields).getByRole('button', { name: 'Show on graph', exact: true });
    if ((await show.count()) !== 1) return { ok: false, detail: 'no Show on graph control on the fields' };
    await show.click();
    await sleep(600);
    const name = await openViewName();
    if (name !== 'Graph') return { ok: false, detail: `open view after Show on graph: ${name}` };
    const g = await settledGraph();
    await shot('06-show-on-graph');
    const node = g.nodes.find((n) => n.label === PARTY);
    const named = !!node && (await graphNamesSelection(node));
    const near = node ? g.nodes.filter((n) => n.inView && neighbours.has(node.id) && neighbours.get(node.id).has(n.id)) : [];
    const ok = !!node && named && node.inView && node.fontPx >= MIN_TEXT_PX - 0.01 && near.length >= 1;
    return {
      ok,
      detail: `Graph is open; Graph names ${PARTY} as its selection (label and id beside the canvas): ${named}; its node is ${node && node.inView ? 'inside' : 'NOT inside'} the view at ${node ? `${node.fontPx.toFixed(1)}px` : '-'}${node && node.marked ? ', drawn apart from the other nodes of its kind' : ''}; ${near.length} of its neighbours in view`,
    };
  });

  await check('c6.4', 6, 'the graph viewport stays while the author switches views (chapter 104, Views)', async () => {
    const before = await settledGraph();
    await openView('Kits');
    await openView('Graph');
    const after = await settledGraph();
    const node = after.nodes.find((n) => n.label === PARTY);
    const named = !!node && (await graphNamesSelection(node));
    return { ok: before.camera === after.camera && named, detail: `Graph -> Kits -> Graph: camera ${before.camera} -> ${after.camera}; ${PARTY} still the selection: ${named}` };
  });

  // =========================================================================
  // Fit (criteria 3 and 4)
  // =========================================================================
  let fitted = null;
  await check('c3.5', 3, 'Fit is an action of the author: it brings the whole graph into the canvas, at another camera than the opening one', async () => {
    const before = await settledGraph();
    await button('Fit').click();
    fitted = await settledGraph();
    await shot('07-after-fit');
    const all = fitted.nodes.length > 0 && fitted.nodes.every((n) => n.inView);
    const zoomOpen = cameraZoom(opening.camera);
    const zoomFit = cameraZoom(fitted.camera);
    const ok = all && fitted.camera !== before.camera && zoomFit !== zoomOpen;
    return {
      ok,
      detail: `after Fit ${fitted.nodes.filter((n) => n.inView).length} of ${fitted.nodes.length} nodes in the canvas, zoom ${zoomFit} (label font ${Math.min(...fitted.nodes.map((n) => n.fontPx)).toFixed(1)}px); opening zoom ${zoomOpen}`,
    };
  });

  await check('c4.8', 4, 'when Fit has brought the whole graph into the viewport, the marks remain visible inside the rectangle', async () => {
    if (!fitted || !fitted.minimap) return { ok: false, detail: 'no minimap after Fit' };
    const vp = fitted.minimap.viewport;
    if (!vp || !vp.shown) return { ok: false, detail: 'no viewport rectangle after Fit' };
    const painted = await paintedMarks(fitted);
    const outsideRect = fitted.minimap.marks.filter((m) => !inside(m.rect, vp.rect, 1.5));
    const unseen = painted.filter((p) => !p.painted);
    const covers = Math.max(vp.rect.w / fitted.minimap.rect.w, vp.rect.h / fitted.minimap.rect.h);
    const ok = fitted.nodes.length > 0 && fitted.minimap.marks.length === fitted.nodes.length && outsideRect.length === 0 && unseen.length === 0 && covers >= 0.85;
    return {
      ok,
      detail: `${fitted.minimap.marks.length} marks, ${fitted.minimap.marks.length - outsideRect.length} inside the rectangle, ${painted.length - unseen.length} visibly painted; the rectangle ${fmt(vp.rect)} spans ${(covers * 100).toFixed(0)}% of the map ${fmt(fitted.minimap.rect)} in its longer direction`,
    };
  });

  // =========================================================================
  // Criterion 2: World at this size
  // =========================================================================
  const expectStacked = size.width < STACK_BELOW_PX;
  let worldLayout = null;

  await check('c2.0', 2, 'World lists every vendor, product and Pop of the world, and the config sections of chapter 74', async () => {
    await openView('World');
    const text = await page.locator(SEL.view('World')).innerText();
    const parties = worldGraph.nodes.filter((n) => ['vendor', 'product', 'pop'].includes(n.kind));
    const missing = parties.filter((n) => !text.includes(n.label)).map((n) => n.label);
    const sections = ['Scenario', 'Simulation', 'World', 'Pipeline', 'Money', 'FX', 'Calendars', 'Regions'];
    const lower = text.toLowerCase();
    const noSection = sections.filter((name) => !new RegExp(`(^|\\n)\\s*${name.toLowerCase()}\\s*(\\n|$)`).test(lower));
    return {
      ok: parties.length > 0 && missing.length === 0 && noSection.length === 0,
      detail: `${parties.length - missing.length} of ${parties.length} vendors, products and Pops listed` + (missing.length ? ` (missing: ${missing.slice(0, 3).join(', ')})` : '') + `; sections listed: ${sections.length - noSection.length} of ${sections.length}` + (noSection.length ? ` (missing: ${noSection.join(', ')})` : ''),
    };
  });

  await check('c2.5', 2, 'a config section opens on World without the graph: Scenario shows its labeled fields beside the list', async () => {
    await openView('World');
    const scenario = (((opened.document || {}).parsed || {}).scenario) || {};
    const values = Object.values(scenario).filter((v) => typeof v === 'string' || typeof v === 'number').map(String);
    await page.locator(SEL.view('World')).getByRole('button', { name: /^Scenario/ }).first().click();
    await sleep(600);
    await shot('07b-world-section');
    const fields = page.locator(SEL.worldFields);
    const text = (await fields.count()) ? await fields.innerText() : '';
    const shownValues = values.filter((v) => text.includes(v));
    const graph = await page.locator(SEL.canvas).count();
    const name = await openViewName();
    return {
      ok: name === 'World' && graph === 0 && values.length > 0 && shownValues.length === values.length,
      detail: `open view ${name}; ${shownValues.length} of ${values.length} values of the scenario section shown in the fields (${values.join(', ')}); graph canvases on the page: ${graph}`,
    };
  });
  await check(
    'c2.1',
    2,
    expectStacked
      ? `at ${SIZE_TAG} (narrower than ${STACK_BELOW_PX}px) World stacks the list above the fields of the selected party`
      : `at ${SIZE_TAG} World shows the party list and the selected party's labeled fields together, side by side`,
    async () => {
      await openView('World');
      await page.locator(SEL.worldList).getByText(PARTY, { exact: true }).first().click();
      await page.waitForFunction((s) => document.querySelectorAll(s).length >= 3, SEL.fieldRow, { timeout: 8000 });
      await sleep(400);
      await shot('08-world-selected');
      worldLayout = await page.evaluate((sel) => {
        const W = window.__wb;
        const list = document.querySelector(sel.worldList);
        const fields = document.querySelector(sel.worldFields);
        const view = document.querySelector(sel.view);
        const items = Array.from(document.querySelectorAll(sel.worldItem));
        const rows = Array.from(fields.querySelectorAll(sel.fieldRow));
        return {
          view: W.rect(view),
          list: W.rect(list),
          fields: W.rect(fields),
          listShown: W.shown(list) && W.inViewport(list),
          fieldsShown: W.shown(fields) && W.inViewport(fields),
          itemsInWindow: items.filter((el) => W.reachable(el)).length,
          items: items.length,
          rowsInWindow: rows.filter((el) => W.reachable(el)).length,
          rows: rows.length,
          title: (fields.textContent || '').slice(0, 200),
        };
      }, { ...PSEL, view: SEL.view('World') });
      const { list, fields, view } = worldLayout;
      const together = worldLayout.listShown && worldLayout.fieldsShown && worldLayout.itemsInWindow >= 2 && worldLayout.rowsInWindow >= 3;
      const vOverlap = Math.min(list.b, fields.b) - Math.max(list.t, fields.t);
      const hOverlap = Math.min(list.r, fields.r) - Math.max(list.l, fields.l);
      const side = fields.l >= list.r - 2 && vOverlap >= 200;
      const stacked = fields.t >= list.b - 2 && hOverlap >= 0.8 * view.w;
      const ok = together && (expectStacked ? stacked : side);
      return {
        ok,
        detail: `list ${fmt(list)}, fields ${fmt(fields)}: ${side ? 'side by side' : stacked ? 'stacked' : 'neither side by side nor stacked'}; in the window without scrolling: ${worldLayout.itemsInWindow} of ${worldLayout.items} list entries, ${worldLayout.rowsInWindow} of ${worldLayout.rows} labeled fields`,
      };
    },
  );

  await check('c2.2', 2, `at ${SIZE_TAG} the field labels and values of the selected party can be read`, async () => {
    const out = await page.evaluate(
      ({ sel, minPx, minContrast, party }) => {
        const W = window.__wb;
        const fields = document.querySelector(sel.worldFields);
        const labels = Array.from(fields.querySelectorAll(sel.fieldLabel));
        const values = Array.from(fields.querySelectorAll(sel.fieldValue));
        const bad = [];
        let minFont = Infinity;
        let minRatio = Infinity;
        const look = (el, what) => {
          const r = W.readability(el, minPx, minContrast, fields);
          minFont = Math.min(minFont, r.px);
          if (r.contrast !== null) minRatio = Math.min(minRatio, r.contrast);
          if (!r.text) bad.push(`${what} with no text`);
          else if (r.problems.length) bad.push(`${what} "${r.text}": ${r.problems.join(', ')}`);
        };
        labels.forEach((el) => look(el, 'label'));
        values.forEach((el) => look(el, 'value'));
        const rows = Array.from(fields.querySelectorAll(sel.fieldRow));
        const unpaired = rows.filter((row) => !row.querySelector(sel.fieldLabel) || !row.querySelector(sel.fieldValue)).length;
        // The fields must not need sideways scrolling.
        const sideways = fields.scrollWidth > fields.clientWidth + 1;
        return {
          labels: labels.length,
          values: values.length,
          unpaired,
          sideways,
          names: (fields.textContent || '').includes(party),
          minFont,
          minRatio,
          bad,
        };
      },
      { sel: PSEL, minPx: MIN_TEXT_PX, minContrast: MIN_CONTRAST, party: PARTY },
    );
    const ok = out.names && out.labels >= 3 && out.values >= 3 && out.unpaired === 0 && !out.sideways && out.bad.length === 0;
    return {
      ok,
      detail: `${out.labels} labels, ${out.values} values of ${PARTY}; smallest font ${out.minFont.toFixed(1)}px (floor ${MIN_TEXT_PX}px), lowest contrast ${out.minRatio === Infinity ? 'n/a' : out.minRatio.toFixed(2)} (floor ${MIN_CONTRAST})` +
        (out.sideways ? '; the fields scroll sideways' : '') +
        (out.bad.length ? `; ${out.bad.length} not readable: ${out.bad.slice(0, 3).join('; ')}` : '; none cut off or outside the window'),
    };
  });

  if (expectStacked) {
    await check('c2.3', 2, 'stacked World: the author can return to the list (chapter 104, World)', async () => {
      // Scroll the fields away from the list first, as an author reading them does.
      await page.evaluate((s) => window.__wb.scrollAll(document.querySelector(s), true), SEL.view('World'));
      const back = page.getByRole('button', { name: /back to (the )?list|^list$/i });
      if ((await back.count()) < 1) return { ok: false, detail: 'no control that returns to the list' };
      await back.first().click();
      await sleep(400);
      const seen = await page.evaluate((sel) => {
        const W = window.__wb;
        const items = Array.from(document.querySelectorAll(sel.worldItem));
        return { first: items.length ? W.reachable(items[0]) : false, inWindow: items.filter((el) => W.reachable(el)).length };
      }, PSEL);
      await page.evaluate((s) => window.__wb.scrollAll(document.querySelector(s), false), SEL.view('World'));
      return { ok: seen.first && seen.inWindow >= 2, detail: `after "${(await back.first().innerText()).trim()}": ${seen.inWindow} list entries in the window, the first one ${seen.first ? 'among them' : 'NOT among them'}` };
    });
  }

  // =========================================================================
  // Every view: the graph only on Graph (1), no three columns (2), the chrome
  // reachable (9)
  // =========================================================================
  const columnsPerView = {};
  const chromeState = async (viewName) =>
    page.evaluate(
      ({ sel, view }) => {
        const W = window.__wb;
        const root = document.querySelector(view);
        const read = () => {
          const out = {};
          ['Undo', 'Save draft', 'Export'].forEach((name) => {
            const el = W.buttonNamed(name);
            out[name] = el ? { reachable: W.reachable(el), disabled: el.disabled } : null;
          });
          const badge = document.querySelector(sel.badge);
          out.badge = badge ? { reachable: W.reachable(badge), text: (badge.textContent || '').trim() } : null;
          const banner = document.querySelector(sel.banner);
          out.banner = banner ? { reachable: W.shown(banner) && W.inViewport(banner), text: (banner.textContent || '').trim() } : null;
          return out;
        };
        const atTop = read();
        W.scrollAll(root, true);
        const atEnd = read();
        W.scrollAll(root, false);
        return { atTop, atEnd };
      },
      { sel: PSEL, view: SEL.view(viewName) },
    );
  const chromeProblems = (state, wantBanner) => {
    const problems = [];
    ['atTop', 'atEnd'].forEach((when) => {
      const s = state[when];
      const where = when === 'atEnd' ? ' after scrolling the view to its end' : '';
      ['Undo', 'Save draft', 'Export'].forEach((name) => {
        if (!s[name]) problems.push(`${name} missing${where}`);
        else if (!s[name].reachable) problems.push(`${name} not in the window${where}`);
      });
      if (!s.badge) problems.push(`validity badge missing${where}`);
      else if (!s.badge.reachable) problems.push(`validity badge not in the window${where}`);
      if (wantBanner) {
        if (!s.banner) problems.push(`hard-error banner missing${where}`);
        else if (!s.banner.reachable) problems.push(`hard-error banner not in the window${where}`);
      }
    });
    return problems;
  };

  const graphAbsent = [];
  const chromeValid = [];
  let validBadge = '';
  for (const v of VIEWS) {
    try {
      await openView(v);
      const found = await page.evaluate(
        (sel) => ({
          canvases: document.querySelectorAll(sel.canvas).length,
          nodes: document.querySelectorAll(sel.node).length,
          minimaps: document.querySelectorAll(sel.minimap).length,
          edges: document.querySelectorAll('.react-flow__edge').length,
        }),
        PSEL,
      );
      if (v !== 'Graph' && (found.canvases || found.nodes || found.minimaps || found.edges)) {
        graphAbsent.push(`${v}: ${found.canvases} canvas, ${found.nodes} nodes, ${found.minimaps} minimap`);
      }
      const columns = await page.evaluate(
        ({ app, view }) => {
          const W = window.__wb;
          const root = document.querySelector(app) || document.body;
          const viewEl = document.querySelector(view);
          const grids = [root, viewEl && viewEl.parentElement, viewEl].filter(Boolean).map((el) => W.gridColumns(el));
          return { side: W.sideBySide(root), grid: Math.max(0, ...grids) };
        },
        { app: SEL.app, view: SEL.view(v) },
      );
      columnsPerView[v] = columns;
      const state = await chromeState(v);
      validBadge = (state.atTop.badge && state.atTop.badge.text) || validBadge;
      const problems = chromeProblems(state, false);
      if (problems.length) chromeValid.push(`${v}: ${problems.join(', ')}`);
    } catch (err) {
      graphAbsent.push(`${v}: could not be opened (${String(err.message).split('\n')[0]})`);
      chromeValid.push(`${v}: could not be opened`);
    }
  }

  await check('c1.4', 1, 'the graph is absent from World, Kits, Checks, Assistant and Draft', async () => ({
    ok: graphAbsent.length === 0,
    detail: graphAbsent.length ? graphAbsent.join('; ') : 'no canvas, node, edge or minimap on any of the five',
  }));

  await check('c2.4', 2, `at ${SIZE_TAG} no view uses a three-column page`, async () => {
    const lines = VIEWS.map((v) => {
      const c = columnsPerView[v];
      return c ? `${v} ${c.side.count}${c.side.count > 1 ? ` (${c.side.widths.join('+')}px)` : ''}` : `${v} ?`;
    });
    const three = VIEWS.filter((v) => !columnsPerView[v] || columnsPerView[v].side.count >= 3 || columnsPerView[v].grid >= 3);
    return { ok: three.length === 0, detail: `panes side by side per view: ${lines.join(', ')}` + (three.length ? `; three columns or more on: ${three.join(', ')}` : '') };
  });

  await check('c9.0', 9, 'the bar shows the draft name and whether the draft is saved (chapter 104, Chrome)', async () => {
    const session = await currentSession();
    const out = await page.evaluate(
      ({ chrome, label }) => {
        const W = window.__wb;
        const bar = document.querySelector(chrome);
        if (!bar) return null;
        const holder = Array.from(bar.querySelectorAll('input, span, strong, h1, h2, div')).find(
          (el) => (el.tagName === 'INPUT' ? el.value === label : el.children.length === 0 && (el.textContent || '').trim() === label),
        );
        return {
          name: !!holder && W.reachable(holder),
          cut: !!holder && holder.scrollWidth > holder.clientWidth + 1,
          width: holder ? Math.round(holder.clientWidth) : 0,
          saved: /saved/i.test(bar.innerText || ''),
        };
      },
      { chrome: SEL.chrome, label: session ? session.label : '' },
    );
    if (!out) return { ok: false, detail: 'no bar above the views' };
    const detail = `draft name "${session ? session.label : ''}" on the bar: ${out.name}${out.cut ? ` (cut off in a ${out.width}px field; the rest is reached by moving the caret)` : ''}; saved state shown: ${out.saved}`;
    if (out.name && out.saved && out.cut) return { info: true, detail };
    return { ok: out.name && out.saved, detail };
  });

  await check('c9.1', 9, 'Undo, Save draft, Export and the validity badge are in the window on every view, also with the view scrolled to its end', async () => ({
    ok: chromeValid.length === 0 && /valid/i.test(validBadge),
    detail: chromeValid.length ? chromeValid.join('; ') : `all four on each of the six views; the badge reads "${validBadge}"`,
  }));

  // =========================================================================
  // Criterion 7: Checks (the default world)
  // =========================================================================
  const readDiagnostics = async () =>
    page.locator(SEL.diagnostic).evaluateAll((rows) =>
      rows.map((row) => {
        const names = Array.from(row.querySelectorAll('button')).map((b) => (b.textContent || '').trim());
        return { code: row.getAttribute('data-code') || '', text: (row.textContent || '').trim(), buttons: names };
      }),
    );
  const sessionDiagnostics = async () => {
    const s = await currentSession();
    if (!s) return [];
    return [...(s.validation.errors || []), ...(s.validation.warnings || [])];
  };

  await check('c7.1', 7, 'Checks lists every diagnostic with its code and message, and each offers Open party; Show on graph when a graph target exists', async () => {
    await openView('Checks');
    await shot('09-checks');
    const rows = await readDiagnostics();
    const expected = await sessionDiagnostics();
    if (!expected.length) return { ok: false, detail: 'the default world has no diagnostic to show the rule with' };
    const problems = [];
    expected.forEach((d) => {
      const row = rows.find((r) => r.text.includes(d.code) && r.text.includes(d.message));
      if (!row) {
        problems.push(`${d.code}: not listed with its code and message`);
        return;
      }
      if (d.path && !row.text.includes(d.path)) problems.push(`${d.code}: location ${d.path} not shown`);
      if (!row.buttons.includes('Open party')) problems.push(`${d.code}: no Open party`);
      const hasTarget = !!(d.node_id || d.edge_id);
      if (hasTarget && !row.buttons.includes('Show on graph')) problems.push(`${d.code}: has a graph target and no Show on graph`);
      if (!hasTarget && row.buttons.includes('Show on graph')) problems.push(`${d.code}: no graph target, yet Show on graph is offered`);
    });
    if (rows.length !== expected.length) problems.push(`${rows.length} rows for ${expected.length} diagnostics`);
    return { ok: problems.length === 0, detail: problems.length ? problems.join('; ') : `${rows.length} diagnostic(s): ${rows.map((r) => `${r.code} [${r.buttons.join(', ')}]`).join('; ')}` };
  });

  const openPartyOf = async (diag) => {
    const row = page.locator(SEL.diagnostic, { hasText: diag.message }).first();
    await row.getByRole('button', { name: 'Open party', exact: true }).click();
    await sleep(900);
    const name = await openViewName();
    const fields = page.locator(SEL.worldFields);
    const text = name === 'World' && (await fields.count()) ? await fields.innerText() : '';
    const id = String(diag.node_id || '').split(':').pop().split('/').pop();
    return { name, shows: !!id && text.includes(id), id, rows: name === 'World' ? await fields.locator(SEL.fieldRow).count() : 0 };
  };

  await check('c7.2', 7, 'Open party shows the party the diagnostic names in World', async () => {
    const expected = (await sessionDiagnostics()).filter((d) => d.node_id);
    if (!expected.length) return { ok: false, detail: 'no diagnostic of the default world names a party' };
    const diag = expected[0];
    const out = await openPartyOf(diag);
    await shot('10-open-party');
    return { ok: out.name === 'World' && out.shows && out.rows >= 3, detail: `${diag.code} names ${diag.node_id}: open view ${out.name}, the fields show "${out.id}": ${out.shows}, labeled fields: ${out.rows}` };
  });

  await check('c7.3', 7, 'Show on graph of a diagnostic opens Graph with its target inside the view', async () => {
    const expected = (await sessionDiagnostics()).filter((d) => d.node_id);
    if (!expected.length) return { ok: false, detail: 'no diagnostic of the default world has a graph target' };
    const diag = expected[0];
    await openView('Checks');
    const row = page.locator(SEL.diagnostic, { hasText: diag.message }).first();
    await row.getByRole('button', { name: 'Show on graph', exact: true }).click();
    await sleep(600);
    const name = await openViewName();
    if (name !== 'Graph') return { ok: false, detail: `open view after Show on graph: ${name}` };
    const g = await settledGraph();
    const node = g.nodes.find((n) => n.id === diag.node_id);
    const ok = !!node && node.inView && node.fontPx >= MIN_TEXT_PX - 0.01;
    return { ok, detail: `${diag.code} targets ${diag.node_id}: ${node ? `${node.inView ? 'inside' : 'NOT inside'} the view at ${fmt(node.rect)}, label ${node.fontPx.toFixed(1)}px` : 'node not drawn'}` };
  });

  // =========================================================================
  // Criterion 8: Kits, Assistant, Draft
  // =========================================================================
  const widthUse = async (viewName) =>
    page.evaluate(
      (view) => {
        const W = window.__wb;
        const root = document.querySelector(view);
        return { view: W.rect(root), content: W.contentSpan(root), window: window.innerWidth, sideways: document.documentElement.scrollWidth > window.innerWidth + 1 };
      },
      SEL.view(viewName),
    );
  const widthVerdict = (m) => {
    const fullView = m.view.w >= m.window - 2;
    const share = m.view.w ? m.content.w / m.view.w : 0;
    return {
      ok: fullView && share >= WIDTH_SHARE && !m.sideways && m.content.r <= m.window + 1,
      detail: `view ${Math.round(m.view.w)}px of a ${m.window}px window, content spans ${Math.round(m.content.w)}px (${(share * 100).toFixed(0)}%, floor ${WIDTH_SHARE * 100}%)${m.sideways ? ', the page scrolls sideways' : ''}`,
    };
  };

  await check('c8.1', 8, 'Kits uses the width of the view and lists each kit with the party shape it creates', async () => {
    await openView('Kits');
    const kits = await page.locator(SEL.kitItem).evaluateAll((els) => els.filter((e) => window.__wb.shown(e)).map((e) => (e.textContent || '').trim().slice(0, 40)));
    const m = await widthUse('Kits');
    // In Inspect no form is open, so the catalogue alone must not sit in a narrow column.
    const verdict = widthVerdict(m);
    return { ok: kits.length > 0 && m.view.w >= m.window - 2 && !m.sideways, detail: `${kits.length} kits listed; ${verdict.detail}` };
  });

  let kitPreviewed = false;
  await check('c8.2', 8, 'a kit can be chosen on Kits: its form opens in the same view, beside or under the catalogue, and uses the width', async () => {
    await setMode('Edit');
    await openView('Kits');
    // The entry whose own name is the kit (other entries name it as a companion).
    const index = await page.locator(SEL.kitItem).evaluateAll(
      (els, kit) => els.findIndex((el) => ((/kit_[a-z_]+/.exec(el.textContent || '') || [''])[0] === kit)),
      KIT,
    );
    if (index < 0) return { ok: false, detail: `the catalogue has no ${KIT}` };
    await page.locator(SEL.kitItem).nth(index).getByRole('button').first().click();
    await sleep(700);
    await shot('11-kit-form');
    const state = await page.evaluate((sel) => {
      const W = window.__wb;
      const view = document.querySelector(sel.view);
      const form = view ? view.querySelector('form') : null;
      const catalogue = document.querySelector(sel.kitItem) ? document.querySelector(sel.kitItem).parentElement : null;
      const dialog = document.querySelector('[role="dialog"]');
      return {
        form: form ? W.visibleRect(form) : null,
        formShown: !!form && W.shown(form),
        inputs: form ? form.querySelectorAll('input, select, textarea').length : 0,
        catalogue: catalogue ? W.visibleRect(catalogue) : null,
        dialog: !!dialog && W.shown(dialog),
        graph: document.querySelectorAll(sel.canvas).length,
      };
    }, { ...PSEL, view: SEL.view('Kits') });
    if (!state.formShown) return { ok: false, detail: `no form in the Kits view after choosing a kit${state.dialog ? ' (a dialog opened instead)' : ''}` };
    const m = await widthUse('Kits');
    const verdict = widthVerdict(m);
    const f = state.form;
    const c = state.catalogue;
    const both = !!c && c.h >= 40 && f.h >= 100;
    const side = both && f.l >= c.r - 2;
    const under = both && f.t >= c.b - 2;
    const placed = expectStacked ? under : side;
    // Together the two parts take the width: stacked, each of them does.
    const wide = both && (expectStacked ? Math.min(c.w, f.w) : c.w + f.w) >= WIDTH_SHARE * m.view.w;
    return {
      ok: verdict.ok && wide && !state.dialog && state.graph === 0 && state.inputs > 0 && placed,
      detail: `what is seen of the form ${fmt(f)} with ${state.inputs} inputs, of the catalogue ${c ? fmt(c) : '-'}: the form is ${side ? 'beside' : under ? 'under' : 'neither beside nor under'} the catalogue (expected ${expectStacked ? 'under' : 'beside'} at ${SIZE_TAG}); ${verdict.detail}`,
    };
  });

  await check('c8.3', 8, 'the chosen kit can be previewed from Kits (the preview of spec 97 opens and waits for a confirm)', async () => {
    const view = page.locator(SEL.view('Kits'));
    const form = view.locator('form').first();
    // The ids the kit creates: take the unused ids the form suggests.
    const suggestions = form.getByRole('button', { name: /^unused id/i });
    const n = await suggestions.count();
    for (let i = 0; i < n; i += 1) {
      // A suggestion may leave the form once it is taken.
      const left = await suggestions.count();
      if (!left) break;
      await suggestions.nth(Math.min(i, left - 1)).click();
    }
    // The money fact the kit requires.
    const amount = form.getByLabel('cash_opening_amount', { exact: true });
    if (await amount.count()) await amount.fill('1000');
    await form.getByRole('button', { name: 'Preview', exact: true }).click();
    const dialog = page.locator('[role="dialog"]');
    await dialog.first().waitFor({ timeout: 10000 });
    await sleep(500);
    await shot('12-kit-preview');
    const text = await dialog.first().innerText();
    const confirm = dialog.first().getByRole('button', { name: /confirm|apply/i });
    const hasConfirm = (await confirm.count()) > 0;
    const session = await currentSession();
    const pending = session ? session.pending_previews.length : 0;
    const unchanged = session ? session.revision === 0 : false;
    kitPreviewed = hasConfirm && pending > 0;
    // Leave the draft as it is: cancel the preview.
    const cancel = dialog.first().getByRole('button', { name: /cancel|close|discard/i });
    if (await cancel.count()) await cancel.first().click();
    else await page.keyboard.press('Escape');
    await sleep(400);
    return {
      ok: kitPreviewed && unchanged && text.includes(KIT),
      detail: `preview dialog opened: ${text.length} characters, confirm control: ${hasConfirm}, previews pending at the service: ${pending}, draft revision still 0: ${unchanged}`,
    };
  });

  await check('c8.4', 8, 'Assistant uses the width of the view and holds the connection fields (base URL, API key, model, Connect)', async () => {
    await openView('Assistant');
    await shot('13-assistant');
    const fields = await page.evaluate((view) => {
      const W = window.__wb;
      const root = document.querySelector(view);
      const byLabel = (re) =>
        Array.from(root.querySelectorAll('input, select')).find((el) => {
          const label = el.labels && el.labels[0] ? el.labels[0].textContent : el.getAttribute('aria-label') || '';
          const near = el.closest('label, div') ? el.closest('label, div').textContent : '';
          return re.test(label || '') || re.test((near || '').slice(0, 40));
        });
      const state = (el) => (el ? { reachable: W.reachable(el), width: Math.round(el.getBoundingClientRect().width), type: el.type } : null);
      const connect = Array.from(root.querySelectorAll('button')).find((b) => /^connect$/i.test((b.textContent || '').trim()));
      return { baseUrl: state(byLabel(/base url/i)), apiKey: state(byLabel(/api key/i)), model: state(byLabel(/^\s*model/i)), connect: state(connect) };
    }, SEL.view('Assistant'));
    const m = await widthUse('Assistant');
    const verdict = widthVerdict(m);
    const missing = ['baseUrl', 'apiKey', 'model', 'connect'].filter((k) => !fields[k] || !fields[k].reachable);
    // The connection itself uses the width: each of its three fields, not only the text around them.
    const narrow = ['baseUrl', 'apiKey', 'model'].filter((k) => fields[k] && fields[k].width < WIDTH_SHARE * m.view.w);
    if (narrow.length) {
      return { ok: false, detail: `narrower than ${WIDTH_SHARE * 100}% of the ${Math.round(m.view.w)}px view: ${narrow.map((k) => `${k} ${fields[k].width}px`).join(', ')}` };
    }
    return {
      ok: missing.length === 0 && verdict.ok,
      detail: (missing.length ? `not in the window: ${missing.join(', ')}; ` : `base URL ${fields.baseUrl.width}px, API key ${fields.apiKey.width}px (${fields.apiKey.type}), model ${fields.model.width}px, Connect; `) + verdict.detail,
    };
  });

  let draftText = '';
  await check('c8.5', 8, 'Draft uses the width of the view and holds the draft YAML and Validate (with Normalize and Analyze)', async () => {
    await openView('Draft');
    await shot('14-draft');
    const yaml = page.locator(SEL.view('Draft')).locator('textarea');
    if ((await yaml.count()) < 1) return { ok: false, detail: 'no YAML text on Draft' };
    draftText = await yaml.first().inputValue();
    const session = await currentSession();
    const same = !!session && draftText === session.document.yaml_text;
    const area = await yaml.first().evaluate((el) => ({ w: el.getBoundingClientRect().width, reachable: window.__wb.shown(el) && window.__wb.inViewport(el) }));
    const controls = {};
    for (const name of ['Validate', 'Normalize', 'Analyze']) {
      const b = page.locator(SEL.view('Draft')).getByRole('button', { name, exact: true });
      controls[name] = (await b.count()) === 1 && (await b.evaluate((el) => window.__wb.reachable(el)));
    }
    const m = await widthUse('Draft');
    const verdict = widthVerdict(m);
    const missing = Object.keys(controls).filter((k) => !controls[k]);
    return {
      ok: same && area.reachable && area.w >= WIDTH_SHARE * m.view.w && missing.length === 0 && verdict.ok,
      detail: `YAML of the open draft shown: ${same} (${draftText.length} characters, text area ${Math.round(area.w)}px wide); ${missing.length ? `not in the window: ${missing.join(', ')}` : 'Validate, Normalize and Analyze in the window'}; ${verdict.detail}`,
    };
  });

  // =========================================================================
  // Criterion 9 with hard errors: the banner on every view
  // =========================================================================
  let invalidMade = false;
  await check('c9.2', 9, 'a draft with hard errors (made through the session API) is open on the page', async () => {
    await setMode('Inspect').catch(() => {});
    const session = await currentSession();
    if (!session) throw new Error('no draft open at the service');
    const pops = (((session.document || {}).parsed || {}).world || {}).pops || [];
    if (!pops.length) throw new Error('the draft has no Pop to make invalid');
    const operations = [
      // A rate outside [0, 1] on a Pop: a hard error that names a party.
      { op: 'update_pop', args: { pop_id: pops[0].pop_id, daily_active: 1.5 } },
      // An intake window below 1: a hard error with no graph target.
      { op: 'set_simulation', args: { intake_window_ms: 0 } },
    ];
    const preview = await api('POST', `/session/${session.session_id}/preview`, { operations });
    if (preview.status !== 200) throw new Error(`preview answered ${preview.status}`);
    const applied = await api('POST', `/session/${session.session_id}/apply`, { preview_id: preview.body.preview_id });
    if (applied.status !== 200) throw new Error(`apply answered ${applied.status}`);
    invalidMade = applied.body.valid === false;
    await page.reload();
    await page.waitForSelector(SEL.session, { timeout: 15000 });
    await sleep(900);
    await shot('15-invalid-draft');
    const codes = (applied.body.validation.errors || []).map((e) => e.code);
    return { ok: invalidMade, detail: `the service reports ${codes.length} hard error(s): ${codes.join(', ')}` };
  });

  const chromeInvalid = [];
  let invalidBadge = '';
  let bannerText = '';
  let invalidGraphNodes = 0;
  for (const v of VIEWS) {
    try {
      await openView(v);
      const state = await chromeState(v);
      invalidBadge = (state.atTop.badge && state.atTop.badge.text) || invalidBadge;
      bannerText = (state.atTop.banner && state.atTop.banner.text) || bannerText;
      const problems = chromeProblems(state, true);
      if (problems.length) chromeInvalid.push(`${v}: ${problems.join(', ')}`);
      if (v === 'Graph') invalidGraphNodes = (await settledGraph()).nodes.length;
    } catch (err) {
      chromeInvalid.push(`${v}: could not be opened (${String(err.message).split('\n')[0]})`);
    }
  }

  await check('c9.3', 9, 'with hard errors the banner, Undo, Save draft, Export and the validity badge are in the window on every view, also scrolled to its end', async () => {
    if (!invalidMade) return { ok: false, detail: 'no invalid draft could be made' };
    const saysErrors = /error/i.test(bannerText);
    const badgeInvalid = /invalid/i.test(invalidBadge);
    return {
      ok: chromeInvalid.length === 0 && saysErrors && badgeInvalid,
      detail: chromeInvalid.length ? chromeInvalid.join('; ') : `on each of the six views; the badge reads "${invalidBadge}"; banner: "${bannerText.replace(/\s+/g, ' ').slice(0, 110)}"`,
    };
  });

  await check('c9.4', 9, 'the invalid draft is still visualized, and Export is refused with the reason (chapter 104, Chrome)', async () => {
    if (!invalidMade) return { ok: false, detail: 'no invalid draft could be made' };
    await openView('Checks');
    const downloads = [];
    const onDownload = (d) => downloads.push(d);
    page.on('download', onDownload);
    await button('Export').click();
    await sleep(900);
    page.off('download', onDownload);
    await shot('16-export-refused');
    const refusal = page.locator(SEL.exportRefusal);
    const text = (await refusal.count()) ? await refusal.first().innerText() : '';
    const visible = (await refusal.count()) ? await refusal.first().evaluate((el) => window.__wb.shown(el) && window.__wb.inViewport(el)) : false;
    return {
      ok: invalidGraphNodes > 0 && downloads.length === 0 && visible && /error/i.test(text),
      detail: `Graph draws ${invalidGraphNodes} nodes of the invalid draft; Export: ${downloads.length} download(s), refusal ${visible ? 'shown in the window' : 'NOT shown'}: "${text.replace(/\s+/g, ' ').slice(0, 90)}"`,
    };
  });

  await check('c7.4', 7, 'Checks of the invalid draft: every diagnostic has its code, message and location and Open party; one without a graph target says so', async () => {
    if (!invalidMade) return { ok: false, detail: 'no invalid draft could be made' };
    await openView('Checks');
    await shot('17-invalid-checks');
    const rows = await readDiagnostics();
    const expected = await sessionDiagnostics();
    const problems = [];
    expected.forEach((d) => {
      const row = rows.find((r) => r.text.includes(d.code) && r.text.includes(d.message));
      if (!row) {
        problems.push(`${d.code}: not listed with its code and message`);
        return;
      }
      if (d.path && !row.text.includes(d.path)) problems.push(`${d.code}: location ${d.path} not shown`);
      if (!row.buttons.includes('Open party')) problems.push(`${d.code}: no Open party`);
      const hasTarget = !!(d.node_id || d.edge_id);
      if (hasTarget && !row.buttons.includes('Show on graph')) problems.push(`${d.code}: has a graph target and no Show on graph`);
      if (!hasTarget && row.buttons.includes('Show on graph')) problems.push(`${d.code}: no graph target, yet Show on graph is offered`);
      if (!hasTarget && !/no graph target/i.test(row.text)) problems.push(`${d.code}: has no graph target and the row does not say so`);
    });
    if (rows.length !== expected.length) problems.push(`${rows.length} rows for ${expected.length} diagnostics`);
    return { ok: expected.length > 0 && problems.length === 0, detail: problems.length ? problems.join('; ') : rows.map((r) => `${r.code} [${r.buttons.join(', ')}${/no graph target/i.test(r.text) ? ', says: no graph target' : ''}]`).join('; ') };
  });

  await check('c7.5', 7, 'Open party of a hard error shows the named party in World', async () => {
    if (!invalidMade) return { ok: false, detail: 'no invalid draft could be made' };
    const diag = (await sessionDiagnostics()).find((d) => d.severity === 'error' && d.node_id);
    if (!diag) return { ok: false, detail: 'no hard error names a party' };
    await openView('Checks');
    const out = await openPartyOf(diag);
    await shot('18-invalid-open-party');
    return { ok: out.name === 'World' && out.shows && out.rows >= 3, detail: `${diag.code} names ${diag.node_id}: open view ${out.name}, the fields show "${out.id}": ${out.shows}, labeled fields: ${out.rows}` };
  });

  await check('c9.5', 9, 'Undo on the bar takes the hard errors back: the banner goes and the badge reads valid', async () => {
    if (!invalidMade) return { ok: false, detail: 'no invalid draft could be made' };
    const undo = button('Undo');
    if (!(await undo.isEnabled())) return { ok: false, detail: 'Undo is disabled although the draft has a change to undo' };
    await undo.click();
    await sleep(900);
    const banner = await page.locator(SEL.banner).count();
    const badge = ((await page.locator(SEL.badge).innerText().catch(() => '')) || '').trim();
    const session = await currentSession();
    return { ok: banner === 0 && /^valid/i.test(badge) && !!session && session.valid === true, detail: `banner shown: ${banner > 0}; badge "${badge}"; the service reports valid: ${session ? session.valid : 'no session'}` };
  });

  // =========================================================================
  // Criterion 10: the viewer flow of chapter 74 on the unchanged document
  // =========================================================================
  const normalizedByService = draftText ? await api('POST', '/normalize', { yaml_text: draftText }) : null;
  const analyzedByService = draftText ? await api('POST', '/analyze', { yaml_text: draftText }) : null;
  const expectedNormalized = normalizedByService && normalizedByService.body ? normalizedByService.body.normalized_yaml : null;
  const readDownload = async (download) => {
    const file = await download.path();
    return file ? fs.readFileSync(file, 'utf8') : '';
  };

  await check('c10.1', 10, 'Export of the unchanged default world downloads its normalized YAML', async () => {
    if (!draftText) throw new Error('the draft YAML could not be read on Draft');
    const [download] = await Promise.all([page.waitForEvent('download', { timeout: 10000 }), button('Export').click()]);
    const text = await readDownload(download);
    const ok = text.length > 0 && text === expectedNormalized;
    return { ok, detail: `downloaded ${download.suggestedFilename()}, ${text.length} characters; equal to POST /normalize of the same text: ${text === expectedNormalized}` };
  });

  await check('c10.2', 10, 'closing the draft returns the page to World, with the six views still there and no draft open', async () => {
    await openView('Draft');
    await openMenu();
    await button('Close').click();
    await sleep(700);
    // A draft with unsaved changes asks first: discard.
    const dialog = page.locator('[role="dialog"]');
    if (await dialog.count()) {
      const discard = dialog.first().getByRole('button', { name: /discard/i });
      if (await discard.count()) await discard.first().click();
      await sleep(700);
    }
    const name = await openViewName();
    const tabs = await page.locator('[role="tab"]').count();
    const session = await currentSession();
    return { ok: name === 'World' && tabs === 6 && !session, detail: `open view ${name}; ${tabs} views; draft open at the service: ${session ? session.session_id : 'none'}` };
  });

  await check('c10.3', 10, 'viewer: a YAML file loads into Draft with no draft open', async () => {
    if (!draftText) throw new Error('the draft YAML could not be read on Draft');
    await openView('Draft');
    const input = page.locator(SEL.view('Draft')).locator('input[type="file"]');
    if ((await input.count()) < 1) return { ok: false, detail: 'no file input on Draft' };
    await input.first().setInputFiles({ name: 'world.yaml', mimeType: 'application/x-yaml', buffer: Buffer.from(draftText, 'utf8') });
    await sleep(1200);
    // Either the text is on Draft with no draft open, or the file is open as a draft.
    const session = await currentSession();
    if (session) {
      const same = session.document.yaml_text === draftText;
      const name = await openViewName();
      const parties = await page.locator(SEL.worldItem).count();
      // Close it again: the checks that follow are the flow with no draft open.
      await openMenu();
      await button('Close').click();
      await sleep(700);
      const dialog = page.locator('[role="dialog"]');
      if (await dialog.count()) {
        const discard = dialog.first().getByRole('button', { name: /discard/i });
        if (await discard.count()) await discard.first().click();
        await sleep(700);
      }
      return { ok: same && name === 'World' && parties > 0, detail: `the file opened as a draft with the same text: ${same}; view ${name}, ${parties} entries listed; closed again` };
    }
    const yaml = page.locator(SEL.view('Draft')).locator('textarea').first();
    const value = await yaml.inputValue();
    return { ok: value === draftText, detail: `the text area on Draft holds the file (${value.length} characters): ${value === draftText}; no draft opened` };
  });

  await check('c10.3b', 10, 'viewer: YAML can be pasted into Draft with no draft open', async () => {
    if (!draftText) throw new Error('the draft YAML could not be read on Draft');
    if (await currentSession()) throw new Error('a draft is still open');
    await openView('Draft');
    const yaml = page.locator(SEL.view('Draft')).locator('textarea').first();
    const editable = await yaml.evaluate((el) => !el.readOnly && !el.disabled);
    if (!editable) return { ok: false, detail: 'the YAML text on Draft cannot be edited with no draft open' };
    await yaml.fill(draftText);
    const value = await yaml.inputValue();
    return { ok: value === draftText, detail: `the text area holds the pasted text (${value.length} characters): ${value === draftText}` };
  });

  await check('c10.4', 10, 'viewer: Validate reports the unchanged document valid', async () => {
    await button('Validate').click();
    await page.waitForFunction((s) => !!document.querySelector(s) && /valid/i.test(document.querySelector(s).textContent || ''), SEL.badge, { timeout: 15000 });
    const badge = ((await page.locator(SEL.badge).innerText()) || '').trim();
    const said = await page.locator(SEL.view('Draft')).innerText();
    return { ok: /^valid/i.test(badge), detail: `badge "${badge}"; Draft says: "${(said.match(/Last run[^\n]*/) || [''])[0].slice(0, 90)}"` };
  });

  await check('c10.5', 10, 'viewer: Normalize shows the normalized preview on Draft', async () => {
    await button('Normalize').click();
    await page.waitForSelector(SEL.normalized, { timeout: 15000 });
    await sleep(400);
    const text = await page.locator(SEL.normalized).first().evaluate((el) => ('value' in el && el.value ? el.value : el.textContent) || '');
    const same = text.trim() === String(expectedNormalized || '').trim();
    return { ok: text.trim().length > 0 && same, detail: `normalized preview ${text.length} characters; equal to POST /normalize of the same text: ${same}` };
  });

  await check('c10.6', 10, 'viewer: Analyze visualizes the document: Graph draws its nodes with the minimap, World lists its parties, Checks its diagnostics', async () => {
    await button('Analyze').click();
    await sleep(1800);
    await shot('19-viewer-analyzed');
    const expectedNodes = analyzedByService && analyzedByService.body && analyzedByService.body.graph ? analyzedByService.body.graph.nodes.length : -1;
    const expectedDiagnostics = analyzedByService && analyzedByService.body ? (analyzedByService.body.errors || []).length + (analyzedByService.body.warnings || []).length : -1;
    await openView('Graph');
    const g = await settledGraph();
    await shot('20-viewer-graph');
    const nodes = g ? g.nodes.length : 0;
    const marks = g && g.minimap ? g.minimap.marks.length : 0;
    await openView('World');
    const parties = await page.locator(SEL.worldItem).count();
    const hasParty = (await page.locator(SEL.worldList).innerText().catch(() => '')).includes(PARTY);
    await openView('Checks');
    const rows = await page.locator(SEL.diagnostic).count();
    const ok = nodes === expectedNodes && marks === nodes && nodes > 0 && hasParty && rows === expectedDiagnostics;
    return { ok, detail: `Graph ${nodes} nodes (POST /analyze: ${expectedNodes}), ${marks} minimap marks; World lists ${parties} entries, ${PARTY} among them: ${hasParty}; Checks ${rows} diagnostics (POST /analyze: ${expectedDiagnostics})` };
  });

  await check('c10.7', 10, 'viewer: the normalized YAML of the unchanged document downloads from Draft', async () => {
    await openView('Draft');
    const control = page.locator(SEL.view('Draft')).getByRole('button', { name: /download/i });
    if ((await control.count()) < 1) return { ok: false, detail: 'no download control on Draft' };
    const [download] = await Promise.all([page.waitForEvent('download', { timeout: 10000 }), control.first().click()]);
    const text = await readDownload(download);
    return { ok: text.length > 0 && text === expectedNormalized, detail: `downloaded ${download.suggestedFilename()}, ${text.length} characters; equal to POST /normalize of the same text: ${text === expectedNormalized}` };
  });

  await check('c10.8', 10, 'the page raised no script error during the run', async () => ({
    ok: pageErrors.length === 0,
    detail: pageErrors.length ? pageErrors.slice(0, 3).join('; ') : 'none',
  }));

  // --- leave the service with no draft --------------------------------------
  await discardCurrentSession().catch(() => {});
  await browser.close();

  const count = (status) => results.filter((r) => r.status === status).length;
  process.stdout.write('\n');
  for (let c = 1; c <= 10; c += 1) {
    const own = results.filter((r) => r.criterion === c);
    const failed = own.filter((r) => r.status === 'FAIL');
    process.stdout.write(
      `criterion ${String(c).padStart(2)}: ${own.length} checks, ${own.filter((r) => r.status === 'PASS').length} pass, ${failed.length} fail, ${own.filter((r) => r.status === 'INFO').length} info` +
        (failed.length ? ` (${failed.map((r) => r.id).join(', ')})` : '') +
        '\n',
    );
  }
  process.stdout.write('not checked here: criterion 10 "No simulation outcome changes" (no browser can show it; the Python suite holds it).\n');
  process.stdout.write(`RESULT ${SIZE_TAG}: ${count('PASS')} PASS, ${count('FAIL')} FAIL, ${count('INFO')} INFO\n`);
  process.exit(count('FAIL') > 0 ? 1 : 0);
}

main().catch(async (err) => {
  process.stderr.write(`The check stopped: ${String((err && err.stack) || err)}\n`);
  if (browserRef) await browserRef.close().catch(() => {});
  await discardCurrentSession().catch(() => {});
  process.exit(2);
});
