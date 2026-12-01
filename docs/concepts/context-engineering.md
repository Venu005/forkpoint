# Context engineering

**In one sentence:** context engineering is deciding *what the model sees* on every
request. Forkpoint builds a stable prompt from versioned instructions and project notes,
keeps each tool result bounded, tracks how full the context window is, and when it gets too
full, replaces older turns with a summary in a way current Claude models accept.

Code: `src/forkpoint/context/` (`window.py`, `compaction.py`, `memory.py`),
`src/forkpoint/prompts/`, `tools/registry.py` (truncation), `loop.py` (when to compact).
User guide: [Context, project notes and MCP tools](../context-and-mcp.md).

## What is "context", and why engineer it?

A model has no memory between requests. Each request sends **everything** it should know:
the system prompt, the tool definitions and the whole conversation so far. That's the
**context**, and it has a hard size limit (the **context window**, in tokens).

On a long agent run the conversation keeps growing: every file read and every test log is
added. Three problems follow:

1. **It stops fitting.** Past the window, the API rejects the request.
2. **Cost grows with every step.** The whole context is sent, and billed, on every call.
3. **Quality drops.** A context full of old, irrelevant output makes it harder for the model
   to focus on what matters now.

So context engineering is a set of choices: **what to put in, what to keep small, and what
to drop or summarize, and when.**

## The layers of context in Forkpoint

```mermaid
flowchart TB
    subgraph Request["What one request contains"]
        direction TB
        SYS["System prompt<br/>prompts/coding_v1.md (versioned)"]
        NOTES["+ Project notes<br/>FORKPOINT.md or AGENTS.md (≤ 20,000 chars)"]
        TOOLS["Tool definitions<br/>generated schemas, sorted by name"]
        TASK["First user message: the task<br/>(+ a summary of earlier work, after compaction)"]
        HIST["Conversation: assistant turns + tool results<br/>(each result ≤ 20,000 chars)"]
    end
    SYS --- NOTES
    STABLE["Stable across steps<br/>(cache-friendly prefix)"] -.- SYS & NOTES & TOOLS
    GROWS["Grows every step<br/>(what compaction manages)"] -.- HIST
```

The layout is deliberate: the parts that never change during a run (system prompt, notes,
tools) come first, and the part that grows comes last. That keeps the start of every request
identical, which is what providers' **prompt caching** relies on, and it keeps request
hashes stable for replay.

## 1. Instructions: a versioned system prompt

The system prompt lives in a file (`prompts/coding_v1.md`), not inside code. It's short and
behavioral: look before changing, make focused edits with `edit_file`, check your work with
the tests, don't edit tests unless asked, don't repeat a blocked call, and end with a
summary.

Because prompts are files with a version in the name, and the full config (including the
prompt) is recorded in `run.start`, you can always see which prompt produced a run. You can
also **fork with a new prompt** (`--prompt new_prompt.md`) and compare. That's how you test a
prompt change against real runs.

## 2. Project notes: standing instructions

If the project has a `FORKPOINT.md` (or, failing that, an `AGENTS.md`) at its root, it's
appended to the system prompt under `# Project notes (FORKPOINT.md)`, capped at 20,000
characters. That's where a project says *how to run its tests*, code style, or what not to
touch. The demo repo's notes tell the agent to use `uvx pytest -q`, which solved a real
failure where the agent couldn't find pytest.

This is the same convention coding agents use (`CLAUDE.md`, `AGENTS.md`): the repository
carries its own instructions for agents.

## 3. Bounded tool results

Every tool result passes through `truncate_output()`: at most 20,000 characters, keeping the
first 70% and the last 30% with a marker in between. The tail is kept because test failures
and stack traces usually end there. Without this, one `cat` of a big file could take a large
share of the window in a single step. See [Tools and MCP](tools-and-mcp.md).

## 4. Knowing how full the context is

Before each step, the loop needs to know roughly how big the next request will be. It uses
a **hybrid count**:

```mermaid
flowchart LR
    U["real numbers from the last response<br/>input + cache read + cache write + output tokens<br/>(everything the provider already counted)"]
    E["+ an estimate for what was added since<br/>the new tool results, ≈ 4 characters per token<br/>(+4 tokens per message)"]
    U --> SUM["estimated size of the next request"]
    E --> SUM
    SUM --> CMP{"≥ threshold?<br/>70% of the window"}
```

- The provider's **reported usage** is exact for everything it has already seen, so the
  estimate only covers the new tool results.
- The **window size** comes from a table of known models (`CONTEXT_WINDOWS`), then a
  per-provider default (Anthropic 200k, OpenAI 128k, Ollama 8,192), then 128k. You can
  override it with `--context-window`. Ollama matters here: its default window is tiny unless
  configured.
- The **threshold** is 70% of the window (or `compact_at_tokens`), leaving headroom for the
  model's reply and the next round of tool results.

## 5. Compaction: summarize the past, keep the present

When the threshold is crossed (never on step 1, and never in the middle of a tool round),
the loop calls `compact()`:

```mermaid
flowchart TB
    subgraph Before["Before: the conversation"]
        direction LR
        B0["user: TASK"] --> B1["asst 1"] --> B2["results 1"] --> B3["asst 2"] --> B4["results 2"] --> B5["..."] --> B6["asst 9"] --> B7["results 9"] --> B8["asst 10"] --> B9["results 10"]
    end
    subgraph Work["compact(keep_turns = 4)"]
        direction TB
        W1["split_point: start of the 4th-from-last assistant turn"]
        W2["older part → plain-text transcript<br/>each tool result clipped to first 40 + last 10 lines,<br/>lines cut at 500 chars"]
        W3["one model call with a summarizer prompt:<br/>keep goal, what was tried and what happened,<br/>exact paths, names, numbers and errors; invent nothing<br/>(max 8,000 output tokens)"]
        W1 --> W2 --> W3
    end
    subgraph After["After"]
        direction LR
        A0["user: TASK<br/>+ &lt;summary_of_earlier_work&gt;…&lt;/summary_of_earlier_work&gt;<br/>Older messages were replaced by this summary. Continue the task."] --> A1["asst 7<br/>(thinking removed)"] --> A2["results 7"] --> A3["..."] --> A4["asst 10<br/>(thinking removed)"] --> A5["results 10"]
    end
    Before --> Work --> After
```

The rules, and why each one exists:

| Rule | Why |
|---|---|
| **The task is never summarized**; it stays word for word as the first block | losing or paraphrasing the goal is the worst thing a summary can do |
| **The last 4 assistant turns are kept** (with their results) | the model needs its most recent reasoning and outputs exactly, not a paraphrase |
| **The cut is at an assistant turn** | a tool call and its result must never be separated; APIs reject a result whose call is missing |
| **Earlier summaries are folded into the next one** | after several compactions there's still one summary, not a growing stack |
| **The summarizer gets clipped tool results** | it needs the gist of outputs, not 20,000-character logs |
| **Kept turns lose their thinking blocks** | see the next section |
| **Only between steps** | a half-finished tool round can't be summarized consistently |

The summary call is a normal model call, so its tokens and cost are added to the run's usage.
It's marked with a context variable (`COMPACTION_CALL`) so the recorder logs it as a
compaction request rather than a loop step.

### The thinking-block rule (append-only histories)

Current Claude models think before they answer, and when tools are involved, that
**thinking must be sent back** on the next request, unchanged (it's signed). The API checks
that the history around those blocks hasn't been edited. If you rewrite older turns but keep
an old thinking block, the request can be rejected or the reasoning dropped.

So Forkpoint compacts in the shape the API accepts:

1. The summary **replaces every older turn** (no partial edits in the middle).
2. **Kept turns have their provider blocks removed** (`_without_provider_blocks`), so no
   reasoning from before the edit is ever sent again.
3. From then on the conversation is **append-only** again, so new thinking blocks stay
   valid.

That's what "shaped for Claude's history-editing rules" means in the README. The same
compacted history also works for OpenAI and Ollama, which ignore provider blocks anyway.

### Compaction and recording

- The recorder logs the summary request and response (`purpose: "compaction"`), a
  `context.compaction` event (`before_tokens`, `after_tokens`, `removed_messages`,
  `kept_messages`, the summary text), and the next `llm.request` with `reset: true`, because
  the history was replaced.
- **Replay repeats the recorded decision**: it compacts at exactly the recorded steps and
  serves the recorded summary. A change in token estimates can't make a replay compact at a
  different step.
- The viewer shows compactions on the timeline, with the token counts before and after.

## What's not built yet (good next steps)

| Idea | What it would add |
|---|---|
| **Prompt caching** | mark the stable prefix (system, tools) and recent turns as cacheable. Re-sent context would cost a fraction of the price. `Usage` already tracks cache read and write tokens, and the pricing table has `cache_read` prices, so mostly the request side is missing |
| **Clearing old tool results** | before a full summary, replace old tool outputs with a placeholder ("result cleared, re-run if needed"). Cheaper than a summary call, and keeps the model's own reasoning untouched |
| **Memory across runs** | a notes file the agent can write during a run and later runs read |
| **Sub-agents** | delegate a search to a child agent with a fresh context, and keep only its conclusion |

## Check your understanding

1. Why does a growing context hurt cost *and* quality, not just fit?
2. Why put the stable parts of the request first?
3. How does the loop estimate the next request's size, and why is it mostly exact?
4. Why can't compaction cut between a tool call and its result?
5. Why are thinking blocks removed from the kept turns?
6. Why does replay repeat recorded compaction decisions instead of recomputing them?
