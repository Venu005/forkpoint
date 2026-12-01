# Observability and the viewer

**In one sentence:** observability in Forkpoint is *derived from the recording*: the same
event log becomes OpenTelemetry traces (GenAI semantic conventions) for tools like Jaeger or
Langfuse, a web viewer for humans, and MCP tools for other agents, without any tracing code
in the agent loop.

Code: `src/forkpoint/otel/exporter.py`, `src/forkpoint/ui/api.py`, `ui/web/`,
`src/forkpoint/mcp_server/server.py`. User guides: [MCP server and OpenTelemetry](../mcp-and-otel.md),
[Web viewer](../viewer.md).

## One log, many views

```mermaid
flowchart LR
    LOG[("runs/&lt;id&gt;.jsonl<br/>event log")] --> OT["otel/exporter.py<br/>events → spans"]
    LOG --> API["ui/api.py (FastAPI)<br/>run_view(): events → steps"]
    LOG --> MCP["mcp_server<br/>list / get / diff / search / replay"]
    LOG --> CLI["record/view.py<br/>forkpoint runs / show / diff"]
    OT -->|OTLP/HTTP| BACK["Jaeger · Langfuse · Phoenix ·<br/>any OpenTelemetry backend"]
    API --> WEB["React viewer<br/>runs · timeline · compare · evals"]
    MCP --> AGENTS["Claude Code · Cursor · other MCP clients"]
```

Building views **after the fact** from the log, instead of instrumenting the loop, has three
benefits:

1. **The loop stays simple.** There's no tracing code to maintain inside it.
2. **Any old run can be exported or viewed**, with its real timings, even one recorded
   before you set up a tracing backend.
3. **Every view agrees,** because they all read the same source of truth.

## OpenTelemetry in two minutes

**OpenTelemetry (OTel)** is the vendor-neutral standard for traces, metrics and logs. A
**trace** is a tree of **spans**. A span is one operation with a start time, an end time,
attributes (key-value pairs) and a status. Spans are sent over **OTLP** (here, OTLP over
HTTP) to a backend that stores and visualizes them.

The **GenAI semantic conventions** are OTel's agreed attribute names for LLM and agent
operations (`gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`...).
Using the standard names means any GenAI-aware backend understands Forkpoint's traces
without custom setup.

## How a run becomes a trace

```mermaid
gantt
    title One run as spans (illustrative timings)
    dateFormat  ss
    axisFormat  %Ss
    section invoke_agent forkpoint
    whole run                       :a1, 00, 20s
    section step 1
    chat claude-opus-5-5            :b1, 00, 4s
    execute_tool read_file          :b2, 04, 1s
    execute_tool run_shell          :b3, 04, 3s
    section step 2
    chat claude-opus-5-5            :c1, 07, 5s
    execute_tool edit_file          :c2, 12, 1s
    section step 3
    chat claude-opus-5-5            :d1, 13, 4s
```

| Span | Built from | Key attributes |
|---|---|---|
| `invoke_agent forkpoint` (root) | `run.start` … `run.end` | `gen_ai.operation.name=invoke_agent`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.conversation.id` (run id), `forkpoint.parent_run_id` / `fork_step` for forks |
| `chat {model}` | `llm.request` + `llm.response` | `gen_ai.request.max_tokens`, `gen_ai.response.model`, `gen_ai.response.finish_reasons`, `gen_ai.usage.input_tokens` / `output_tokens` / `cache_read.input_tokens`, `forkpoint.step`, `forkpoint.request_hash`, `forkpoint.compaction` |
| `execute_tool {name}` | `tool.call` + `policy.decision` + `tool.result` | `gen_ai.tool.name`, `gen_ai.tool.call.id`, `forkpoint.policy.action`, error status for error results |

Start and end times come from the event timestamps, so the spans show the real timing of
the original run. Failed runs (`error`, `crashed`, `refusal`) set an error status on the root
span.

!!! note "Privacy by default"
    **Message and tool *contents* are not exported**, because traces usually leave the
    machine. Ids, models, token counts, finish reasons, tool names, policy outcomes and errors
    are. The full content stays in the local, redacted event log.

Two ways to export:

- `forkpoint export last --format otlp --endpoint http://localhost:4318` for one run.
- Set `otel_endpoint` (and optional `otel_headers`) in `config.toml` to export every
  recorded run automatically when it finishes. Export failures are reported but never break
  a run.

`examples/otel/docker-compose.yml` starts Jaeger locally to try it out.

## The web viewer

```mermaid
flowchart TB
    subgraph Browser["Browser · React 19 + TypeScript + Vite"]
        RUNS["Runs page<br/>list, filters, pick two to compare<br/>(polls every 5 s)"]
        RUN["Run page<br/>step timeline: reply, tool calls, policy decisions,<br/>compactions, per-step Files diff, Replay button<br/>(polls every 2 s while running)"]
        DIFF["Compare page<br/>aligned steps, first divergence"]
        EV["Evals pages<br/>reports, per-task grid"]
    end
    subgraph Server["forkpoint ui · FastAPI on 127.0.0.1:7777"]
        R1["GET /api/runs · /api/runs/{ref}"]
        R2["GET /api/runs/{ref}/steps/{n}/files<br/>git diff between snapshots"]
        R3["POST /api/runs/{ref}/replay"]
        R4["GET /api/diff?a=&b="]
        R5["GET /api/evals · /api/evals/{name}"]
        SPA["the built SPA (static files inside the package)"]
    end
    RUNS & RUN & DIFF & EV <--> R1 & R2 & R3 & R4 & R5
    Server --> STORE[("run store · snapshots · eval reports")]
```

Design choices:

- **The server shapes the data** (`run_view()` turns events into one entry per step with its
  reply, tool calls, decisions and compaction). The frontend only renders, and the same logic
  can be tested in Python.
- **The React app is built into the Python package** (`src/forkpoint/ui/static/`), so
  `pip install forkpoint` ships the viewer with no Node needed at runtime. The release
  pipeline checks the wheel actually contains it.
- **Polling instead of WebSockets.** A running run is re-fetched every 2 seconds, and the
  list every 5. For a local single-user tool this is simpler and reliable. Streaming would be
  an optimization, not a need.
- **Bound to `127.0.0.1`**: the viewer can read your runs and trigger replays, so it isn't
  exposed on the network.
- **Routing via the URL hash** (`#/runs/<id>`, `#/diff?a=&b=`), so links work without any
  server-side routing.

## The MCP server, as an observability surface

`forkpoint mcp` lets *another agent* inspect your runs: "list my failed runs", "show step 4",
"diff these two", "replay this one". It's the same idea as the viewer, for AI clients
instead of humans. It's read-only unless started with `--allow-run`. Details in
[Tools and MCP](tools-and-mcp.md).

## How Forkpoint relates to LLM observability platforms

Platforms such as Langfuse, Phoenix or LangSmith **observe** LLM apps, mostly in production:
traces, costs, prompt management, online evaluation. Forkpoint is the **harness itself**.
Because it runs the loop, it can do things an observer can't: replay a run through new code,
fork from a step with the files restored, and enforce policy. It also **exports OTel traces
to those platforms**, so they complement each other rather than compete.

## Check your understanding

1. Why build traces from the event log rather than adding spans inside the loop?
2. What's a span, and what are the GenAI semantic conventions for?
3. Why aren't message contents exported?
4. Why does the server shape run data instead of the frontend?
5. Why polling instead of WebSockets here, and when would you switch?
