# How Forkpoint works

These pages explain **how Forkpoint is built and why**, one concept at a time. The
[guides](../getting-started.md) tell you how to *use* each feature; these pages explain the
ideas underneath, with diagrams and pointers into the code. They're written so you can learn
the concepts properly and explain them to someone else.

## The problem in one paragraph

An AI agent is a loop: the model reads the conversation, asks for a tool (read a file, run
a command), sees the result, and repeats until it's done. When a run goes wrong, you want
to know **what it saw at step 7**, **whether it would do the same with today's code**,
**what a different model would have done from that point**, and **whether your last prompt
change made things worse overall**. Most tools only *watch* agents. Forkpoint *is* the
agent harness, so it controls every step, which makes runs safe to repeat, record, replay,
fork and measure.

## The big picture

```mermaid
flowchart TB
    subgraph Entry["Ways in"]
        CLI["CLI<br/>forkpoint run / replay / fork / eval"]
        MCPS["MCP server<br/>forkpoint mcp"]
        UI["Web viewer<br/>forkpoint ui"]
    end

    subgraph Harness["The harness: one run"]
        REC["Recorder<br/>(wraps provider + tools)"]
        LOOP["Agent loop<br/>loop.run_agent"]
        CTX["Context management<br/>notes · truncation · compaction"]
        PROV["Providers<br/>Anthropic · OpenAI · Ollama"]
        GATE["Policy gate<br/>allow · ask · deny"]
        TOOLS["Tool registry<br/>files · shell · MCP tools"]
        SB["Sandbox<br/>workspace copy · Docker"]
    end

    subgraph Data["What gets stored (~/.forkpoint)"]
        DB[("runs.db<br/>SQLite summaries")]
        LOG[("runs/&lt;id&gt;.jsonl<br/>event log")]
        GIT[("workspaces/&lt;id&gt;.git<br/>file snapshots")]
    end

    subgraph Uses["What is built on the stored runs"]
        REPLAY["Replay · Fork · Diff"]
        EVALS["Evals · CI regression gate"]
        OTEL["OpenTelemetry export"]
    end

    CLI --> REC
    REC --> LOOP
    LOOP --> CTX
    LOOP --> PROV
    LOOP --> GATE --> TOOLS --> SB
    REC --> DB & LOG & GIT
    LOG --> REPLAY & EVALS & OTEL
    GIT --> REPLAY
    REPLAY -->|feeds recorded answers back into| LOOP
    MCPS --> LOG
    UI --> LOG
```

Three ideas hold the design together:

1. **A small, framework-free loop** that only talks to two interfaces: a `Provider` (the
   model) and a `ToolExecutor` (the tools). Everything else is added *around* it.
2. **Decorators instead of hooks.** Recording, policy checks and replay are wrappers that
   implement the same interfaces. The loop doesn't know whether it's being recorded,
   guarded or replayed.
3. **The event log is the source of truth.** Replay, fork, diff, the viewer, the MCP server
   and OpenTelemetry traces are all *read from* the recording, not wired into the loop.

## One run, end to end

```mermaid
sequenceDiagram
    autonumber
    participant U as You (CLI)
    participant S as Sandbox
    participant R as Recorder
    participant L as Agent loop
    participant P as Provider (LLM)
    participant G as Policy gate
    participant T as Tools

    U->>S: forkpoint run "fix the bug" --repo X
    S-->>U: copy of X in ~/.forkpoint/sandboxes/...
    U->>R: run_recorded(task, config, provider, tools)
    R->>R: run.start event (task, config, policy, version)
    loop every step until done or a budget runs out
        L->>R: provider.complete(messages, tools)
        R->>R: git snapshot of the workspace
        R->>R: llm.request event (new messages + request hash)
        R->>P: real API call
        P-->>R: response (text and/or tool calls)
        R->>R: llm.response event
        R-->>L: response
        par each tool call, in parallel
            L->>R: tools.execute(call)
            R->>R: tool.call event
            R->>G: execute(call)
            G->>G: policy.decide → allow / ask / deny
            G->>R: policy.decision event
            G->>T: run the tool (if allowed)
            T-->>G: result (or an error result)
            G-->>R: result
            R->>R: tool.result event
        end
        L->>L: append results, check budgets
    end
    R->>R: final snapshot, run.end event, summary row in SQLite
    R-->>U: run id, answer, steps, tokens, cost
```

## Reading order

| # | Page | What you'll learn |
|---|---|---|
| 1 | [The agent loop and providers](agent-loop.md) | How an agent works, provider-neutral types, stop reasons, budgets |
| 2 | [Tools and MCP](tools-and-mcp.md) | Tool schemas from type hints, errors as results, MCP client and server |
| 3 | [Safety: sandbox, policy, approvals](safety.md) | Defense in depth, shell command parsing, the threat model |
| 4 | [Recording and the event log](recording.md) | Event sourcing, request fingerprints, redaction, the run store |
| 5 | [Replay, fork and diff](replay-fork-diff.md) | Record/replay testing, forking with file restore, comparing runs |
| 6 | [Context engineering](context-engineering.md) | What goes into the context window, truncation, compaction |
| 7 | [Evals and the regression gate](evals.md) | Graders, LLM-as-judge, pass^k vs pass@k, baselines, a tested benchmark |
| 8 | [Observability and the viewer](observability.md) | OpenTelemetry GenAI spans, the web viewer, the MCP server |
| 9 | [Design decisions and trade-offs](design-decisions.md) | Why each choice was made, and what it costs |

## Where the code lives

```mermaid
flowchart LR
    subgraph core["Core"]
        models["models.py<br/>neutral types"]
        loop["loop.py<br/>run_agent"]
        providers["providers/<br/>anthropic · openai · fake"]
    end
    subgraph act["Acting safely"]
        tools["tools/<br/>registry · workspace · mcp"]
        sandbox["sandbox/<br/>workspace · shell"]
        policy["policy/<br/>policy · gate · yaml"]
    end
    subgraph remember["Remembering"]
        record["record/<br/>events · recorder · store · redact"]
        replay["replay/<br/>cassette · replayer · fork · snapshot · diff"]
        context["context/<br/>window · compaction · memory"]
    end
    subgraph measure["Measuring and showing"]
        evals["evals/<br/>task · checks · runner · report · baseline"]
        otel["otel/exporter.py"]
        mcp["mcp_server/server.py"]
        ui["ui/api.py + ui/web (React)"]
    end
    loop --> models
    loop --> providers
    loop --> context
    record --> loop
    replay --> record
    evals --> record
    otel --> record
    mcp --> record
    ui --> record
    policy --> tools --> sandbox
```

All paths are under `src/forkpoint/`, except `ui/web/` (the React app) and `bench/` (the
benchmark tasks).
