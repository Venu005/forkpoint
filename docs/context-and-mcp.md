# Context management and MCP

## Compaction

Long tasks eventually fill the model's context window. Before each step, Forkpoint estimates
how big the next request will be: the real token count the provider reported for the last
response, plus about 4 characters per token for the tool results added since. No extra API
call is needed. When the estimate reaches the threshold, older turns are replaced by a
summary.

| Setting | Default | Flag |
|---|---|---|
| Threshold | 70% of the model's context window | `--context-window N` sets the window |
| Turns kept verbatim | last 4 assistant turns | `RunConfig.compact_keep_turns` |
| On/off | on | `--no-compaction` |

Known windows: current Claude models 1M tokens; unknown Anthropic models 200k; OpenAI 128k;
Ollama 8k (Ollama serves small windows unless you configure more).

### Why it is shaped this way

Current Claude models check edits to a conversation's history. A reasoning ("thinking")
block sent back to the API is only valid if everything before it is byte-identical to when
it was produced. On accounts created on or after 2026-08-31, breaking that rule is a
**400 error**. Naive compaction (summarize old turns, keep recent turns as they are) breaks
it. Forkpoint follows the documented safe pattern:

1. The **task** and a **summary of the older turns** become the first message.
2. The kept turns follow **without their provider-specific blocks** (thinking), so no
   reasoning from before the edit is ever sent again.
3. From then on the conversation is **append-only** again, so new reasoning stays valid.
4. Compaction only happens **between steps**, never in the middle of a tool round, and the
   kept part always starts at an assistant turn.

Anthropic also offers server-side compaction. Forkpoint does its own because it works for
every provider and the summary call is recorded like everything else.

### Recording and replay

The summary request goes through the provider, so it is recorded (`llm.request` /
`llm.response` with `purpose: "compaction"`), but it is not a loop step. A
`context.compaction` event stores the before/after estimates and the summary. The first
request after a compaction stores its full message list (`reset: true`), because the
history was replaced rather than extended.

Replay **repeats the recorded decisions** about when to compact, and serves the summary
from the recording. It doesn't recompute the decisions: logs are redacted, so token
estimates on replay can differ slightly from the original. `tests/fixtures/runs/compaction.jsonl`
keeps this behaviour under CI.

## Project notes

If the project has a `FORKPOINT.md` (or, failing that, an `AGENTS.md`) at its root, its
contents are appended to the system prompt under `# Project notes`. Use it for standing
instructions such as how to run the tests or code style rules. The notes become part of the
recorded run config, so replay and fork see exactly what the original run saw.

## MCP servers

```bash
forkpoint run "Summarize https://example.com" --mcp-config examples/mcp.json --policy examples/policy-mcp.yaml
```

`--mcp-config` takes the usual `mcpServers` JSON:

- `{"command": "...", "args": [...], "env": {...}}` starts a local server over stdio.
- `{"url": "https://.../mcp", "headers": {...}}` connects over streamable HTTP.

Each tool is offered to the model as `<server>__<tool>`, with any character LLM APIs
reject replaced, at most 64 characters. MCP tools pass through the **same policy gate,
recorder and replay** as built-in tools. Under the built-in policy they default to `ask`;
allow them with patterns like `"fetch__*": allow`. Replay never contacts MCP servers: the
recorded results are used.

**Security:** MCP servers run on your machine, **outside the sandbox**, with a minimal
environment (no API keys) plus whatever `env` their config sets. Only add servers you trust.
Server logs go to `$FORKPOINT_HOME/logs/`, not your terminal.
