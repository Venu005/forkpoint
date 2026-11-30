# Trace format

Every run is stored as an append-only event log at `$FORKPOINT_HOME/runs/<run-id>.jsonl`
(one JSON object per line), plus a summary row in `$FORKPOINT_HOME/runs.db`.

`$FORKPOINT_HOME` defaults to `~/.forkpoint`.

## Event envelope

| Field | Meaning |
|---|---|
| `run_id` | e.g. `20261130-081500-c45a82` (time-sortable) |
| `seq` | 1, 2, 3, … within the run |
| `step` | loop step (0 for `run.start`) |
| `ts` | UTC timestamp |
| `type` | one of the types below |
| `parent_seq` | the event that caused this one, if any |
| `payload` | type-specific data (redacted before writing) |

## Event types

| Type | Parent | Payload |
|---|---|---|
| `run.start` | none | `task`, `config` (model, budgets, prompt), `policy`, `forkpoint_version`, `repo`, `sandbox`, `workspace`, `snapshots`, `parent_run_id` / `fork_step` (forks) |
| `llm.request` | none | `request_hash`, `message_count`, `new_messages` (only messages added since the previous request), `config`, `tools_hash`, `tools` (only when the tool list changes), `workspace_snapshot` (git commit of the files before this step), `reset` (true when the history was replaced, e.g. after compaction; `new_messages` is then the full list). Summary requests made by compaction have `purpose: "compaction"` and are not loop steps |
| `llm.response` | `llm.request` | `response` (message, finish reason, usage, model), `duration_ms` |
| `tool.call` | `llm.response` | `call` (id, name, arguments) |
| `policy.decision` | `tool.call` | `action` (allow/ask/deny), `reason`, `outcome` (ran/denied/declined/no_approver), `approval` |
| `tool.result` | `tool.call` | `result` (content, is_error), `duration_ms` |
| `context.compaction` | none | `before_step`, `before_tokens`, `after_tokens`, `removed_messages`, `kept_messages`, `summary` |
| `error` | `llm.request` (if any) | `message`, `provider`, `retryable`, `status_code`, `fatal` |
| `run.end` | none | `stop_reason`, `final_text`, `steps`, `usage`, `cost_usd`, `error`, `duration_s`, `workspace_snapshot` |

## Design choices

- **Written as it happens.** Each event is appended and flushed immediately, so a crash
  leaves a readable log up to that point. A truncated final line is ignored on read.
- **Linear size.** `llm.request` stores only new messages, so a 50-step run doesn't
  store the conversation 50 times. The full conversation can be rebuilt by concatenating
  `new_messages`.
- **Redacted, then hashed.** Secrets (API keys, tokens, private keys, values of env vars
  named like `*_KEY` / `*TOKEN*`) become `[REDACTED]` before writing. `request_hash` is
  computed over the redacted request, so replay (M4) compares exactly what was stored.
- **Causality, not timing.** Parallel tool calls may finish in any order; `parent_seq`
  ties every result and policy decision to its call.
