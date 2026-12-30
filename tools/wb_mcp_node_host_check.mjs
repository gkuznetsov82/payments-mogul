#!/usr/bin/env node
// Second-host check of the World Builder MCP server (spec 101 acceptance
// criterion 4): the official TypeScript SDK client drives the same launch
// command a host config names, with no host-specific tool name.
//
// The SDK is not a dependency of this repository. Install it in a scratch
// directory and run this script from there:
//
//   mkdir /tmp/wb-mcp-host && cd /tmp/wb-mcp-host
//   npm init -y && npm install @modelcontextprotocol/sdk
//   node /path/to/payments-mogul/tools/wb_mcp_node_host_check.mjs [REPO_PATH]
//
// REPO_PATH defaults to the checkout this script sits in. The SDK is resolved
// from the current directory (or from WB_MCP_NODE_SDK_DIR). PYTHON names the
// interpreter (default: python). Prints one JSON result; exits non-zero when
// any check fails.

import { createRequire } from 'node:module';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import process from 'node:process';
import { fileURLToPath } from 'node:url';

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(process.argv[2] ?? path.join(scriptDir, '..'));
const sdkDir = path.resolve(process.env.WB_MCP_NODE_SDK_DIR ?? process.cwd());
const python = process.env.PYTHON ?? 'python';

const result = { ok: false, repo, sdk_dir: sdkDir, checks: {}, failures: [] };

function check(name, passed, detail) {
  result.checks[name] = detail === undefined ? Boolean(passed) : { passed: Boolean(passed), ...detail };
  if (!passed) result.failures.push(name);
}

function body(toolResult) {
  return JSON.parse(toolResult.content[0].text);
}

async function main() {
  const require = createRequire(path.join(sdkDir, 'noop.js'));
  let Client, StdioClientTransport, getDefaultEnvironment;
  try {
    ({ Client } = require('@modelcontextprotocol/sdk/client/index.js'));
    ({ StdioClientTransport, getDefaultEnvironment } = require('@modelcontextprotocol/sdk/client/stdio.js'));
    // The package's own manifest (its `exports` map hides it from require).
    let dir = path.dirname(require.resolve('@modelcontextprotocol/sdk/client/index.js'));
    while (path.basename(dir) !== 'sdk' && dir !== path.dirname(dir)) dir = path.dirname(dir);
    result.sdk_version = JSON.parse(readFileSync(path.join(dir, 'package.json'), 'utf8')).version ?? null;
  } catch (err) {
    result.error = `@modelcontextprotocol/sdk is not installed in ${sdkDir}: ${err.message}`;
    return;
  }

  const draftsDir = mkdtempSync(path.join(tmpdir(), 'wb-mcp-node-drafts-'));
  const transport = new StdioClientTransport({
    command: python,
    args: ['-m', 'engine.world_builder.mcp'],
    cwd: repo,
    env: { ...getDefaultEnvironment(), PAYMENTS_MOGUL_WB_DRAFTS_DIR: draftsDir },
    stderr: 'inherit',
  });
  const client = new Client({ name: 'wb-mcp-node-host-check', version: '1.0.0' });
  try {
    await client.connect(transport); // initialize + notifications/initialized
    const server = client.getServerVersion();
    const capabilities = client.getServerCapabilities() ?? {};
    result.server = server;
    result.protocol_version = client.getNegotiatedProtocolVersion?.() ?? null;
    check('initialize', server?.name === 'payments-mogul-world-builder'
      && 'tools' in capabilities && 'resources' in capabilities && 'prompts' in capabilities,
      { capabilities: Object.keys(capabilities) });

    await client.ping();
    check('ping', true);

    const { tools } = await client.listTools();
    const toolNames = tools.map((t) => t.name);
    const expected = ['open_session', 'get_world_summary', 'get_entity', 'list_diagnostics',
      'list_operations', 'explain_diagnostic', 'preview_operations', 'apply_preview',
      'save_draft', 'list_drafts'];
    check('tools_list', expected.every((n) => toolNames.includes(n))
      && tools.every((t) => t.inputSchema?.type === 'object'), { tools: toolNames });

    const opened = await client.callTool({
      name: 'open_session', arguments: { template: 'prototype_v3_runtime_example' } });
    const session = body(opened);
    check('open_session', !opened.isError && typeof session.session_id === 'string',
      { session_id: session.session_id, attached: session.attached, valid: session.valid });

    const previewed = await client.callTool({
      name: 'preview_operations',
      arguments: { session_id: session.session_id, operations: [{ op: 'set_scenario', args: { seed: 7 } }] },
    });
    const preview = body(previewed);
    check('preview_operations', !previewed.isError && typeof preview.preview_id === 'string'
      && preview.applied === false, { preview_id: preview.preview_id, valid: preview.valid, diff: preview.diff });

    const unconfirmed = await client.callTool({
      name: 'apply_preview', arguments: { session_id: session.session_id, preview_id: preview.preview_id } });
    check('apply_without_confirm_refused', unconfirmed.isError === true
      && body(unconfirmed).reason === 'confirmation_required', { reason: body(unconfirmed).reason });

    const confirmed = await client.callTool({
      name: 'apply_preview',
      arguments: { session_id: session.session_id, preview_id: preview.preview_id, confirm: true },
    });
    check('apply_with_confirm', !confirmed.isError && body(confirmed).applied === true,
      { revision: body(confirmed).revision });

    const { resources } = await client.listResources();
    const uris = resources.map((r) => r.uri);
    const brief = await client.readResource({ uri: 'payments-mogul://brief' });
    const briefFile = readFileSync(
      path.join(repo, 'docs', 'spec', '102-world-builder-learning-path.md'), 'utf8');
    check('brief_resource', uris.includes('payments-mogul://brief')
      && brief.contents[0].text === briefFile, { resources: uris, brief_chars: brief.contents[0].text.length });

    const { prompts } = await client.listPrompts();
    const promptNames = prompts.map((p) => p.name);
    check('prompts_list', ['design_world', 'add_party', 'fee_from_document']
      .every((n) => promptNames.includes(n)), { prompts: promptNames });

    const prompt = await client.getPrompt({ name: 'design_world', arguments: {} });
    check('prompts_get', prompt.messages.length > 0 && prompt.messages[0].content.type === 'text');
  } finally {
    await client.close().catch(() => {});
    rmSync(draftsDir, { recursive: true, force: true });
  }
  result.ok = result.failures.length === 0;
}

main()
  .catch((err) => { result.error = String(err?.stack ?? err); })
  .finally(() => {
    if (result.error) result.ok = false;
    console.log(JSON.stringify(result, null, 2));
    process.exit(result.ok ? 0 : 1);
  });
