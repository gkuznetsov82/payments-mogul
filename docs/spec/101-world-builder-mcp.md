# World Builder MCP

**Status:** Ready. Binding with accepted ADR-0012. Amended 2026-12-30 by decisions 28 and 30–31. Amended 2027-01-02 for the note shape and the refusal shape.
**Binding level:** Interoperability contract for the World Builder MCP server. Tool behavior stays in chapters `97` and `99`. The learning-path brief is `102`.

## Purpose

Specify the MCP surface so Claude Code, Cursor, Claude Desktop, and any other MCP host can add World Builder without a custom adapter.

World Builder is the MCP **server**. The AI application is the MCP **host**. The host may attach other MCP servers in the same session, for example an enterprise query server. World Builder does not call those servers.

Other tools learn Payments Mogul from this server's resources and prompts, and from the brief in `102`. They are not asked to ingest the whole repository.

**Cross-references:** editor **`97`**; fee documents **`99`**; learning path **`102`**; ADR-0012. Protocol: Model Context Protocol, JSON-RPC 2.0.

---

## How a host uses this server

1. The user starts the local World Builder process.
2. The user adds the World Builder MCP server to the host's MCP config: a command the host launches, or a local URL.
3. The host starts a client connection, sends `initialize`, and reads the server capabilities.
4. The host reads the brief resource `payments-mogul://brief` and lists tools, resources, and prompts.
5. The host calls `tools/list`. The model sees those tools next to tools from every other attached server.
6. When the user asks for a world change, the model calls World Builder tools. A mutation is a preview. Confirm stays a user action, as `97` requires.
7. If the same host also has a query server, the model may call that server first, then call World Builder with the numbers it received. World Builder treats those numbers as ordinary operation arguments. It does not know the query server's name.

---

## Required protocol

- MCP protocol. JSON-RPC 2.0.
- First delivery transport: **stdio**. The host launches the server as a local process. This is the form Claude Code, Cursor, and Claude Desktop all accept.
- Optional later transport: Streamable HTTP on localhost, for a World Builder process that is already running. Stdio remains required.
- Capabilities advertised at `initialize`: `tools`, `resources`, and `prompts`.
- No Cursor-only, Claude-only, or Grok-only field in a tool schema.
- Tool names are stable. A rename is a breaking change and needs a spec update.

Launch command, once implemented:

```text
python -m engine.world_builder.mcp
```

The process talks MCP on stdin/stdout. Logs go to stderr. Stdout carries only MCP messages.

---

## Session

- Tools that read or change a world take `session_id`.
- `open_session` creates a session from YAML, a named template, a saved draft id, or the draft already open in the editor UI.
- With `--with-ui`, the MCP process also serves the editor page on `127.0.0.1`, and `open_session` with no source attaches to the draft that page has open. Without that flag the process opens its own session and says so.
- A tool result is JSON. It includes `session_id`, and for a mutation `preview_id` when a preview was created.

---

## Tools

Every tool has a description a host can show the model, and a JSON Schema for its arguments. Required arguments are marked required.

### Editor tools (`97`)

| Tool | Mutates | Arguments |
|---|---|---|
| `open_session` | opens | `yaml_text`, `template`, or `draft_id` |
| `get_world_summary` | no | `session_id` |
| `get_entity` | no | `session_id`, `kind`, `id` |
| `list_diagnostics` | no | `session_id` |
| `list_operations` | no | `session_id` |
| `explain_diagnostic` | no | `session_id`, `code` |
| `preview_operations` | no | `session_id`, `operations[]` |
| `apply_preview` | yes, after confirm | `session_id`, `preview_id`, `confirm` |
| `undo_last` | yes, after confirm | `session_id`, `revision`, `confirm` |
| `save_draft` | local draft only | `session_id`, optional `label` |
| `list_drafts` | no | none |
| `export_world` | no | `session_id` |

### Fee-document tools (`99`)

| Tool | Mutates | Arguments |
|---|---|---|
| `ingest_local_document` | local vault only | `path`, `family` |
| `list_catalogues` | no | none |
| `search_catalogue` | no | `catalogue_id`, `query` |
| `get_catalogue_entry` | no | `catalogue_id`, `entry_id` |
| `link_billing_extract` | local vault only | `catalogue_id`, `billing_path` |
| `propose_fee_template` | local vault only | `catalogue_id`, `entry_ids[]`, `target_slot` |
| `preview_fee_template_import` | no | `session_id`, `template_id`, `bindings` |

`apply_preview` with `confirm` other than `true` is refused. The editor UI confirm token is accepted in place of `confirm: true` when the UI issued it.

`preview_operations` returns the `route_mismatches[]` and `companion_fixes[]` of `97`. Each note in the preview carries `kind`, `message`, and `operation`.

A refused tool returns `ok: false`, a stable `reason`, and a `message`. `confirmation_required` refuses an apply or an undo that was not confirmed. `export_refused` refuses an export the loader would reject and lists the blocking errors. Any other refusal keeps the reason the session or the operation already returns. A refusal carries no document.

`undo_last` reverses the last applied batch, as `POST /session/{id}/undo` does. It is refused unless `confirm` is `true` and `revision` is the session's current revision, so a repeated call or a change made in the page cannot undo the wrong batch. The result names the operations undone.

`export_world` returns the normalized YAML in the tool result under the export gate of `POST /session/{id}/export`. A refusal lists the blocking errors. The tool writes no file.

---

## Resources and prompts

The host is not given the whole repository as its lesson. The server exposes:

| Resource URI | Content |
|---|---|
| `payments-mogul://brief` | The text of `102-world-builder-learning-path.md` |
| `payments-mogul://operations` | The operation catalog of the open session, or of the blank catalog when no session is open |
| `payments-mogul://session/{session_id}/summary` | The same summary `get_world_summary` returns |

| Prompt | Purpose |
|---|---|
| `design_world` | Start from the brief, read the summary, propose operations, wait for confirm |
| `add_party` | Create one kit party and name any missing money facts |
| `fee_from_document` | Run the local fee-document workflow of `99` |

A resource or prompt contains no confidential rate and no vault file contents.

---

## Composition with other servers

- World Builder MCP does not embed a database client, a `bydata` client, or any other enterprise query tool.
- A host that has both servers lets the model call both. Example: the query server returns Pop counts and spend; the model calls `preview_operations` with `update_pop` arguments taken from that result.
- World Builder validates the resulting world. It does not validate the query.
- Credentials for the other server stay in that server and in the host. World Builder never receives them.

---

## Host config shape

A host config names the server, the command, and optional args. The exact file differs by host. The contract is the command and the stdio transport.

Illustrative Claude Code / Cursor shape:

```json
{
  "mcpServers": {
    "payments-mogul-world-builder": {
      "command": "python",
      "args": ["-m", "engine.world_builder.mcp"]
    }
  }
}
```

The working directory is the Payments Mogul checkout, or the command uses the installed module path. The README for World Builder names both.

---

## Security

- The server binds no public port in the stdio delivery.
- Confidential vault files stay local. Tool results follow `99`: structured rows, not raw manual text, unless the session opted in.
- The server does not read the host's model credentials.
- A tool error returns a structured message. It does not dump the vault.

---

## Acceptance criteria

1. A standards-compliant MCP host can `initialize`, `tools/list`, and `tools/call` over stdio.
2. `tools/list` returns every tool in the tables above that the running delivery includes, each with a JSON Schema.
3. `preview_operations` does not change the session document. `apply_preview` without confirm is refused.
4. The same server config works in at least two hosts that speak MCP stdio, with no host-specific tool names.
5. Stdout of the MCP process contains only MCP messages.
6. World Builder MCP starts and serves tools when no other MCP server is present.
7. `resources/list` returns `payments-mogul://brief`, and reading it returns the learning-path brief.
8. `prompts/list` returns `design_world`, `add_party`, and `fee_from_document`.
9. `undo_last` without confirm, or with a stale `revision`, is refused. With both correct it restores the document before the last batch.
10. `export_world` is refused on a draft with a hard error and returns loadable YAML for a valid one.

---

## Deferred

- Streamable HTTP transport.
- A resource that returns the full open YAML or a confidential catalogue source. `export_world` returns only exportable YAML.
- Redo over MCP.
- Any World Builder tool that queries an enterprise database. That remains a separate MCP server owned by that environment.
