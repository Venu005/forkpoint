# M5 Context Management + MCP Client Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Long tasks survive their context window (compaction), projects can give the agent standing notes (`FORKPOINT.md`), and the agent can use tools from any MCP server, all recorded and replayable.

**Spec:** [../../specs/2026-11-30-forkpoint-design.md](../../specs/2026-11-30-forkpoint-design.md) §5.4, §5.6; tasks M5.1–M5.8 in [../../tasks.md](../../tasks.md)

## Findings that shape the design
- **Current Claude models check history edits.** A replayed thinking block is valid only if
  everything before it is byte-identical to when it was produced; on accounts created on or
  after 2026-08-31 a violation is a **400**. The documented safe client-side compaction:
  the summary replaces older turns, and every kept turn has its thinking blocks removed, so no
  pre-edit reasoning is replayed. After that the history is append-only again. Never compact
  mid tool round. (Anthropic's server-side compaction is the provider-specific alternative;
  Forkpoint's is provider-neutral and recorded.)
- **MCP Python SDK is 2.x:** snake_case fields (`input_schema`, `is_error`), `MCPServer`
  replaces `FastMCP`, `streamable_http_client` uses `httpx2`.

## Global Constraints
- Token estimates come from the last response's real usage plus ~4 chars/token for messages
  added since; no extra API calls.
- Compaction happens only between steps (after tool results, before the next request), only if
  there is something older than the kept tail, and the kept tail starts at an assistant turn.
- The summary call goes through the provider (so it's recorded) but is marked as a compaction
  call: it is not a loop step, and replay/fork serve it from a separate queue.
- The recorder detects non-append histories and stores the full message list (`reset: true`).
- MCP servers run on the host, outside the sandbox, with a minimal environment plus the env
  their config gives them. MCP tools default to `ask` under the built-in policy.

## Review Focus
1. Compaction with too few turns → skipped, no summary call.
2. After compaction, a Claude-only reasoning block from before the summary is never re-sent.
3. A run with compaction replays identically (summary served from the recording).
4. An MCP server that fails to start, or a tool that errors → clear message, run continues or exits cleanly.
5. MCP tool names with characters providers reject → sanitised to `[a-zA-Z0-9_-]{1,64}`.

## Tasks
1. `context/window.py`: `context_window(qualified_model, override)`, `estimate_tokens(messages)`.
2. `context/compaction.py`: `Compactor(provider, config)`, `COMPACTION_CALL` context var, `CompactionResult`; loop integration via `RunConfig.compact_at_tokens / compact_keep_turns / context_window`; `LoopObserver.on_compaction`.
3. Recorder: purpose-aware requests, `reset` histories, `context.compaction` event; cassette compaction queue; view shows compactions.
4. `context/memory.py`: `load_project_notes(root)` (`FORKPOINT.md`, then `AGENTS.md`).
5. `tools/mcp.py`: `load_mcp_config(path)`, `MCPToolset` (async context manager) → `Tool`s via `Tool.raw()`; policy tool-name globs.
6. CLI `--mcp-config`, `--context-window`; `examples/mcp.json`; docs.
