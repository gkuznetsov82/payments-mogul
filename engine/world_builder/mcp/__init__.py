"""World Builder MCP server (spec 101): stdio transport, JSON-RPC 2.0.

Launch: `python -m engine.world_builder.mcp [--with-ui [--port N]]`

The server is written against the Model Context Protocol with the standard
library only; this package is `engine.world_builder.mcp` and never imports an
MCP SDK. Its tools are the read and edit operations of spec 97, through the
process-wide session store, so a host can never bypass preview and validation.

- `protocol`   JSON-RPC 2.0 codes and the protocol revisions this server speaks
- `tools`      the editor tools of spec 101 §Editor tools
- `content`    the resources (brief, operation catalog, session summary) and prompts
- `server`     the request dispatcher, the stdio loop and the optional editor UI thread
"""

SERVER_NAME = "payments-mogul-world-builder"
SERVER_TITLE = "Payments Mogul World Builder"
SERVER_VERSION = "0.5.0"

__all__ = ["SERVER_NAME", "SERVER_TITLE", "SERVER_VERSION"]
