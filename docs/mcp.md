# Use the analytics from an MCP client

PropIntel's 12 read-only analytics tools also work in any MCP client, such as Claude Code or Claude Desktop. The numbers and evidence ids are the same as in the web app, because both run the same functions. The tools are defined once, in `app/tools.py`.

The server runs on your own computer over stdio. It uses the read-only database role, has no tool that writes, and should not be exposed on the internet.

## Set up (Windows, PowerShell)

Start the database and load the demo data as described in the [README](../README.md#run-locally). Then, from the repository folder:

```powershell
.venv\Scripts\python -m pip install -e '.[mcp]'
```

**Claude Code**

```powershell
claude mcp add propintel -e PROPINTEL_READER_DSN=postgresql://propintel_reader:propintel-local-reader@127.0.0.1:55432/propintel '--' "$PWD\.venv\Scripts\python.exe" -m app.mcp_server
```

The quotes around `'--'` matter: without them PowerShell can drop it. Remove the server with `claude mcp remove propintel`.

**Claude Desktop**

Open Settings, Developer, Edit Config, and add this to `claude_desktop_config.json`. Replace the path with your own, then restart Claude Desktop.

```json
{
  "mcpServers": {
    "propintel": {
      "command": "C:\\path\\to\\propintel\\.venv\\Scripts\\python.exe",
      "args": ["-m", "app.mcp_server"],
      "env": {
        "PROPINTEL_READER_DSN": "postgresql://propintel_reader:propintel-local-reader@127.0.0.1:55432/propintel"
      }
    }
  }
}
```

The password above is the public one for the local demo database. Never put a hosted database's password in a file you share.

## Try it

- "Use propintel to find which community needs action first, and quote the evidence id."
- "Compare Harbor Point with its closest peers."

## How it is tested

`tests/test_mcp.py` calls every tool through an MCP client and compares the full result with the web API. It also starts the real server over stdio. The Claude Code and Claude Desktop steps above were not run as part of the tests.
