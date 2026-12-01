# The agent loop and providers

**In one sentence:** an agent is a loop that sends the conversation to a model, runs any
tools the model asks for, adds the results to the conversation, and repeats until the
model stops asking for tools or a limit is hit.

Code: `src/forkpoint/loop.py`, `src/forkpoint/models.py`, `src/forkpoint/providers/`.

## What an "agent" actually is

An LLM on its own only produces text. It becomes an *agent* when it's allowed to **act**:
it can call tools, see what happened, and decide what to do next. The pattern is called
**tool use** (or function calling):

1. You send the model a conversation plus a list of **tool definitions** (a name, a
   description and a JSON schema for the arguments).
2. Instead of answering, the model can reply with one or more **tool calls**:
   `read_file(path="calc.py")`.
3. *Your code* runs the tool and sends the **tool result** back as the next message.
4. The model reads the result and either calls more tools or gives a final answer.

The model never runs anything itself. The harness does, which is why the harness decides
what's safe, what's recorded and what's allowed.

## The loop, step by step

A **step** in Forkpoint is one model call plus the tools it requested.

```mermaid
flowchart TD
    START(["run_agent(task, config, provider, tools)"]) --> INIT["messages = [user: task]<br/>check_config (model routable? price known for --max-cost?)"]
    INIT --> STEP{"step ≤ max_steps?"}
    STEP -- no --> MAXSTEPS(["stop: max_steps"])
    STEP -- yes --> COMPACT{"step > 1 and context<br/>over the compaction threshold?"}
    COMPACT -- yes --> SUMMARY["compact(): summarize older turns<br/>(see Context engineering)"]
    COMPACT -- no --> CALL
    SUMMARY --> CALL["provider.complete(messages, tool specs, generation config)"]
    CALL -- ProviderError --> ERR(["stop: error"])
    CALL --> APPEND["append the assistant message<br/>add usage · update context size"]
    APPEND --> HASCALLS{"tool calls in<br/>the response?"}
    HASCALLS -- yes --> RUN["run ALL calls in parallel<br/>asyncio.gather"]
    RUN --> RESULTS["append ONE user message holding<br/>every result, in call order"]
    RESULTS --> BUDGET
    HASCALLS -- no --> PAUSE{"finish reason<br/>= pause?"}
    PAUSE -- yes --> BUDGET
    PAUSE -- no --> DONE(["stop: completed<br/>(or refusal / max_tokens)"])
    BUDGET{"over the token<br/>or cost budget?"} -- yes --> OVER(["stop: token_budget / max_cost"])
    BUDGET -- no --> STEP
```

The whole run is wrapped in `asyncio.timeout(max_wall_seconds)`, so the wall-clock budget can
interrupt a step *while it's running* (a hung command, a slow model) and stop with
`max_time`. When that happens, the shell runner kills the command's whole process group, so
nothing keeps running in the background.

### Why tools run in parallel

Models often ask for several independent things at once ("read these three files"). Running
them with `asyncio.gather` makes a step take as long as its slowest tool, not the sum. The
results go back in **one** message, in the same order as the calls, because the APIs pair
each result with its call by id and expect them together.

### Two kinds of failure, handled differently

| Failure | Example | What happens | Why |
|---|---|---|---|
| **Tool-level** | file not found, bad arguments, command fails, policy denies | becomes an **error result** the model reads; the run continues | the model can recover: try another path, fix its arguments, explain |
| **Provider-level** | API down, bad key, rate limit after retries | the run **stops** with `StopReason.ERROR` | there's no model to recover with |

This rule ("tools never crash the run") is enforced in one place, `ToolRegistry.execute`,
which catches everything and turns it into a `ToolResult(is_error=True)`.

## Stop reasons

Every run ends with exactly one `StopReason` (in `models.py`):

| Stop reason | Meaning |
|---|---|
| `completed` | the model gave an answer without asking for tools |
| `max_steps` | ran out of steps (default 25) |
| `max_tokens` | one response hit the output-token limit |
| `max_cost` | spent the `--max-cost` budget |
| `max_time` | hit the `--max-time` wall-clock budget |
| `token_budget` | used the total-token budget |
| `refusal` | the model declined |
| `error` | the provider failed |

Evals turn these into **failure categories** (`budget`, `error`, `refusal`, `wrong`), so a
report can say *why* trials failed, not just how many. See [Evals](evals.md).

## Budgets: guardrails as code

An agent can loop forever or burn money. Forkpoint enforces limits in the loop, not by
asking the model nicely in the prompt:

- **Steps:** the `for` loop itself.
- **Tokens and cost:** checked after every step from the provider-reported `Usage`.
  Cost uses a price table (`providers/pricing.py`: built-in Anthropic prices, others from
  `config.toml`). If you set `--max-cost` for a model with no known price, the run refuses to
  start rather than silently ignoring the budget.
- **Wall clock:** `asyncio.timeout`, which cancels whatever is running.

## Provider-neutral types

The loop never touches an SDK object. Everything it sees is defined in `models.py` as
frozen Pydantic models:

```mermaid
classDiagram
    class Message {
        role: user | assistant
        content: tuple of blocks
        text()
        tool_calls()
    }
    class TextBlock { text }
    class ToolCall { id; name; arguments; parse_error }
    class ToolResult { tool_call_id; content; is_error }
    class ProviderBlock { provider; raw (opaque dict) }
    class ProviderResponse { message; finish_reason; usage; model }
    class Usage { input_tokens; output_tokens; cache_read_tokens; cache_write_tokens }
    class GenerationConfig { model; max_tokens; system; effort }
    Message "1" o-- "*" TextBlock
    Message "1" o-- "*" ToolCall
    Message "1" o-- "*" ToolResult
    Message "1" o-- "*" ProviderBlock
    ProviderResponse --> Message
    ProviderResponse --> Usage
```

Why this matters:

- **Swapping models is a one-flag change.** `-m claude-opus-5-5`, `-m openai:gpt-5.5` or
  `-m ollama:llama3.2` all run through the same loop. `parse_model()` routes the
  `provider:model` string, and a bare `claude-*` id goes to Anthropic.
- **Recording and replay become simple.** A run is a list of these types, so it serializes to
  JSON and back exactly.
- **Frozen (immutable) models** mean nothing can quietly edit a message after it was sent,
  which matters when you hash requests to detect changes (see [Recording](recording.md)).

### The `ProviderBlock` trick

Some providers return content the harness must **send back unchanged** on the next request
but doesn't need to understand. Claude's **thinking blocks** are the main example: when a
model reasons before calling a tool, the API requires that reasoning to be sent back in the
next turn, exactly as it was (it carries a signature). Forkpoint wraps any such block in a
`ProviderBlock(provider="anthropic", raw={...})`:

- The Anthropic provider sends it back verbatim.
- Other providers drop it, since a thinking block from one vendor means nothing to another.
- Compaction removes these blocks from kept turns (see
  [Context engineering](context-engineering.md)).

### How each provider translates

```mermaid
flowchart LR
    subgraph Neutral["Forkpoint types"]
        M["Message / ToolSpec / GenerationConfig"]
        R["ProviderResponse"]
    end
    subgraph A["AnthropicProvider"]
        A1["to_anthropic_messages()<br/>beta messages API<br/>effort → output_config<br/>refusal fallbacks"]
        A2["from_anthropic_response()<br/>thinking → ProviderBlock"]
    end
    subgraph O["OpenAIProvider / OllamaProvider"]
        O1["to_openai_messages()<br/>system as first message<br/>tool results as role=tool"]
        O2["arguments JSON parsed<br/>bad JSON → ToolCall.parse_error"]
    end
    M --> A1 --> API1(("Claude API")) --> A2 --> R
    M --> O1 --> API2(("OpenAI / Ollama")) --> O2 --> R
```

A detail worth knowing: if a model returns tool arguments that aren't valid JSON, the
OpenAI provider doesn't crash. It creates a `ToolCall` with `parse_error` set, and the
registry sends the error back to the model ("arguments are not valid JSON"), so the model
can retry.

### `FinishReason` vs `StopReason`

- `FinishReason` is why **one response** ended (`end_turn`, `tool_use`, `max_tokens`,
  `refusal`, `pause`...), normalized across providers.
- `StopReason` is why the **whole run** ended.

`pause` is special: some APIs pause a long server-side turn and expect you to send the
conversation back to continue. The loop treats it as "keep going", not as the end of the run.

## The `LoopObserver` hooks

The loop calls `on_response`, `on_tool_result` and `on_compaction` as it goes. The CLI uses
them to print live output (`→ read_file`, `← exit code 0`). The recorder uses
`on_compaction` to log compactions. Observers can only *watch*; they can't change the run,
so adding one can't break replay.

## Check your understanding

1. Why does a tool error not end the run, while a provider error does?
2. Why are all tool results sent back in a single message?
3. What would break if `Message` were mutable?
4. Why is a thinking block stored as an opaque `ProviderBlock` instead of being parsed?
5. How does `--max-time` stop a command that's stuck mid-step?
