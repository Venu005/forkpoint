# Tools and MCP

**In one sentence:** a tool is a typed Python function whose JSON schema is generated from
its type hints and docstring, executed by a registry that never lets a tool failure crash
the run; MCP lets Forkpoint use tools from other servers and expose its own runs as tools.

Code: `src/forkpoint/tools/registry.py`, `tools/workspace.py`, `tools/mcp.py`,
`mcp_server/server.py`.

## Defining a tool: one source of truth

The model needs a description and a JSON schema for every tool. Writing the schema by hand
next to the function means two things that can drift apart. Forkpoint generates it:

```python
@tool
def read_file(path: str, max_lines: int = 200) -> str:
    """Read a text file.

    Args:
        path: File to read, relative to the workspace.
        max_lines: Stop after this many lines.
    """
```

```mermaid
flowchart LR
    F["Python function<br/>type hints + docstring"] --> P["parse the Google-style docstring<br/>summary + per-argument text"]
    F --> H["get_type_hints()<br/>+ defaults from the signature"]
    P --> CM["pydantic.create_model('ReadFileInput', extra='forbid')"]
    H --> CM
    CM --> S["model_json_schema()<br/>strip auto 'title' keys (fewer tokens)"]
    S --> SPEC["ToolSpec(name, description, input_schema)"]
    CM --> V["the same model VALIDATES<br/>the model's arguments at call time"]
```

Two benefits come from that one generated Pydantic model:

1. **The schema the model sees is exactly what the code accepts.** Change a parameter and
   the schema changes with it.
2. **Arguments are validated before the function runs.** `extra="forbid"` rejects
   arguments that don't exist, and type errors are reported back as
   `Invalid arguments: max_lines: Input should be a valid integer`.

A tool without a docstring or a type annotation fails at import time, not at run time.

**Raw tools** (`raw_tool()`) skip this: they come with a ready-made JSON schema and an async
handler taking a dict. MCP tools use this path, since their schema comes from the server.

## Executing a tool: errors become results

`ToolRegistry.execute(call)` is the single place tools run. It **never raises** for a tool
problem:

```mermaid
flowchart TD
    C["ToolCall from the model"] --> PE{"parse_error?<br/>(bad JSON arguments)"}
    PE -- yes --> E1["error result:<br/>Could not run 'x': arguments are not valid JSON"]
    PE -- no --> K{"tool name known?"}
    K -- no --> E2["error result:<br/>Unknown tool 'x'. Available tools: ..."]
    K -- yes --> VAL{"arguments valid<br/>for the schema?"}
    VAL -- no --> E3["error result:<br/>Invalid arguments: path: Field required"]
    VAL -- yes --> RUN["run it<br/>async → await · sync → asyncio.to_thread"]
    RUN -- raises --> E4["error result:<br/>FileNotFoundError: ..."]
    RUN -- returns --> OK["result (strings as-is, other values as JSON)"]
    E1 & E2 & E3 & E4 & OK --> T["truncate to 20,000 characters<br/>(keep 70% start + 30% end)"]
    T --> R["ToolResult back to the loop"]
```

- **Sync tools run in a thread** (`asyncio.to_thread`) so a slow file read doesn't block
  other tools running in parallel.
- **Truncation keeps the end as well as the start,** because that's where test failures
  and error messages usually are. A marker says how much was cut:
  `[... 48,213 characters truncated ...]`. This is the first line of
  [context engineering](context-engineering.md): one noisy command can't fill the context.
- **Specs are sorted by name,** so the tools part of every request is byte-for-byte
  identical between steps. That keeps request hashes stable for replay, and helps provider
  prompt caching.

## The built-in workspace tools

`tools/workspace.py` builds the coding tools for one workspace:

| Tool | Does | Notes |
|---|---|---|
| `read_file` | read a text file | `offset` / `limit` (2,000 lines by default); binary files refused |
| `write_file` | create or overwrite a file | |
| `edit_file` | replace an exact snippet | fails if the snippet isn't found, or is found more than once (unless `replace_all`), which prevents ambiguous edits |
| `list_dir` | list a directory | skips noise like `.git`, `node_modules` |
| `grep` | search file contents | |
| `run_shell` | run a shell command | policy shell rules; minimal environment; timeout (default 120 s, max 600 s) |

Every path argument passes through **one** function, `Workspace.resolve()`, which refuses
anything outside the workspace (see [Safety](safety.md)).

## MCP: the Model Context Protocol

**MCP** is an open protocol for connecting AI applications to tools and data. A **server**
exposes *tools* (callable functions), *resources* (readable data) and *prompts*. A
**client** (the AI app) connects to servers over a **transport**: **stdio** (the client
starts the server as a subprocess and talks over stdin/stdout) or **streamable HTTP** (a
remote URL).

Forkpoint is **both a client and a server**.

```mermaid
flowchart LR
    subgraph Client["Forkpoint as an MCP CLIENT (more tools for the agent)"]
        AG["Agent loop"] --> GATE["Policy gate"] --> REG["ToolRegistry"]
        REG --> MT["MCPToolset<br/>raw tools named server__tool"]
    end
    MT -- stdio --> S1["e.g. mcp-server-fetch<br/>(subprocess)"]
    MT -- streamable HTTP --> S2["remote MCP server"]

    subgraph Server["Forkpoint as an MCP SERVER (runs for other agents)"]
        FS["forkpoint mcp<br/>MCPServer"] --> STORE[("run store")]
    end
    CC["Claude Code / Cursor / any MCP client"] -->|"stdio or --http"| FS
```

### As a client: tools from any MCP server

You pass a standard `mcpServers` JSON file with `--mcp-config`:

```json
{"mcpServers": {
  "fetch": {"command": "uvx", "args": ["mcp-server-fetch"]},
  "docs":  {"url": "https://example.com/mcp", "headers": {"Authorization": "Bearer ..."}}
}}
```

`MCPToolset` connects to each server, lists its tools (following pagination), and wraps each
one as a raw tool:

- **Names become `<server>__<tool>`**, keeping only `[a-zA-Z0-9_-]` and at most 64
  characters, because LLM APIs reject other tool names. The prefix also prevents clashes
  between servers.
- **MCP tools are treated like built-in ones:** same policy gate, same recorder, same
  replay. The default policy is `ask` for unknown tools, so you allow them explicitly, for
  example with a glob: `fetch__*: allow`.
- **Servers run on the host, not in the sandbox,** with a minimal environment plus the `env`
  their config sets. So you should only add servers you trust. The docs say so explicitly.
- **Results** are flattened to text (text parts as-is, `[image content omitted]` for others, structured content as JSON), and
  an MCP error result becomes a tool error result.

### As a server: your runs as tools

`forkpoint mcp` serves the run store to any MCP client, so you can ask Claude Code *"why did
my last run fail?"*:

| MCP tool | What it returns |
|---|---|
| `list_runs` | recent runs, filterable by status or model |
| `get_run` | one run step by step |
| `get_step` | one step in full |
| `diff_runs` | where two runs diverged |
| `search_events` | search inside event logs |
| `replay_run` | replay a run and report whether it's identical |
| `run_eval` | only with `--allow-run`: actually spend money running an eval |

It also exposes **resources**: `forkpoint://runs`, `forkpoint://runs/{id}` and the raw
events. The server is **read-only by default**; anything that costs money or changes state
needs an explicit flag. That's the same "least privilege" idea as the policy gate.

## Check your understanding

1. What are the two jobs of the Pydantic model generated from a tool's signature?
2. Why does truncation keep the *end* of the output?
3. Why are tool specs sorted by name?
4. What's the difference between the stdio and streamable HTTP transports?
5. Why do MCP tool names get a `server__` prefix, and why is MCP server execution a trust
   decision?
