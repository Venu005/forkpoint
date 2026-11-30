# Security policy

## Reporting a vulnerability

Please **don't open a public issue**. Use GitHub's private vulnerability reporting instead:
the repository's **Security** tab → **Report a vulnerability**. You'll get a reply within a
week. Once a fix is released, you'll be credited unless you'd rather not be.

## What counts

Forkpoint runs code written by language models, so these are in scope:

- escaping the workspace (path confinement, symlinks) or the Docker sandbox
- getting a tool call past the policy gate that the policy should deny
- secrets reaching recorded logs, exported traces, or shell commands' environment
- the web viewer or MCP server exposing data or actions they shouldn't

## Know the limits

- The **sandbox is the security boundary.** The shell allow and deny lists catch mistakes, not a
  determined attacker. Use `--sandbox docker` for untrusted tasks.
- `--sandbox none` works on your files in place.
- MCP servers you configure run on your machine, outside the sandbox.
- `forkpoint ui` and `forkpoint mcp --http` have no authentication; they bind to `127.0.0.1`
  by default.
