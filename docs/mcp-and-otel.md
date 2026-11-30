# Forkpoint as an MCP server, and OpenTelemetry export

## MCP server

```bash
forkpoint mcp                  # stdio (what desktop clients launch)
forkpoint mcp --http 8765      # streamable HTTP at http://127.0.0.1:8765/mcp
forkpoint mcp --allow-run      # also offer run_eval (calls models, costs money)
```

| Tool | What it does |
|---|---|
| `list_runs` | Recent runs with status, steps, tokens, cost; filter by status or model |
| `get_run` | A run step by step: replies, tool calls, results, policy decisions |
| `get_step` | One step in full, untruncated |
| `diff_runs` | Two runs side by side, first difference marked |
| `search_events` | Events mentioning some text (a file, an error, a tool), across runs |
| `replay_run` | Replay through the current code with zero model calls; identical or not |
| `run_eval` | *(only with `--allow-run`)* run an eval suite and return the report |

Resources: `forkpoint://runs`, `forkpoint://runs/{run_id}` (summary JSON),
`forkpoint://runs/{run_id}/events` (the JSONL log).

The server is read-only by default and costs nothing to use. Errors (an unknown run id, for
example) come back as readable tool errors.

### Connecting a client

Forkpoint isn't on PyPI yet, so point clients at your checkout with `uv`.

**Claude Code:**

```bash
claude mcp add forkpoint -- uv --directory /path/to/forkpoint run forkpoint mcp
```

**Claude Desktop / Cursor** (`claude_desktop_config.json` or `.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "forkpoint": {
      "command": "uv",
      "args": ["--directory", "/path/to/forkpoint", "run", "forkpoint", "mcp"]
    }
  }
}
```

Then ask things like *"Why did my last Forkpoint run fail?"*, *"Compare the last two runs"*,
or *"Which runs touched paginate.py?"*.

## OpenTelemetry

Recorded runs can be sent to any OTLP/HTTP backend (Jaeger, Grafana Tempo, Honeycomb,
Langfuse, Phoenix...).

```bash
forkpoint export last --format otlp --endpoint http://localhost:4318   # one run
export FORKPOINT_OTEL_ENDPOINT=http://localhost:4318                   # every recorded run
```

Or in `~/.forkpoint/config.toml`:

```toml
otel_endpoint = "http://localhost:4318"

[otel_headers]
Authorization = "Basic ..."   # if your backend needs auth
```

To try it locally: `docker compose -f examples/otel/docker-compose.yml up -d`, run something,
then open Jaeger at http://localhost:16686 (service `forkpoint`).

### Span mapping (OpenTelemetry GenAI conventions)

| Span | From | Key attributes |
|---|---|---|
| `invoke_agent forkpoint` (root) | `run.start` → `run.end` | `gen_ai.operation.name=invoke_agent`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.conversation.id` (run id), `forkpoint.stop_reason`, `forkpoint.cost_usd`, token totals; error status for failed or interrupted runs; `context.compaction` span events |
| `chat {model}` | `llm.request` → `llm.response` / `error` | `gen_ai.usage.input_tokens` (incl. cache), `gen_ai.usage.output_tokens`, `gen_ai.response.finish_reasons`, `forkpoint.step`, `forkpoint.request_hash`, `forkpoint.compaction` |
| `execute_tool {name}` | `tool.call` → `tool.result` | `gen_ai.tool.name`, `gen_ai.tool.call.id`, `forkpoint.policy.action`, `forkpoint.policy.outcome`; error status when the tool failed or was blocked |

Spans are built from the recorded events after the fact. Any past run can be exported with
its real timings, and the agent loop has no tracing code. **Message and tool contents are not
exported**, because traces often leave the machine. A failed automatic export prints a
warning; it never fails the run.
