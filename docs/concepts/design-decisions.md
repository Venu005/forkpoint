# Design decisions and trade-offs

Every design choice gives something up. This page lists Forkpoint's main decisions in a
fixed format: **the choice, why, what it costs, and the alternative**. Being able to say
what a choice costs is what separates a design from a list of features.

## Architecture

### 1. Build our own loop instead of using an agent framework

- **Choice:** a ~300-line loop (`loop.py`) with two interfaces, `Provider` and `ToolExecutor`.
- **Why:** replay and fork need to control *exactly* what is sent to the model and when tools
  run. A framework hides that behind its own abstractions, callbacks and retries, which would
  make byte-exact replay very hard. A small loop is also easy to read and test.
- **Cost:** we implement things frameworks give for free (provider adapters, tool schemas,
  retries via the SDKs), and there's no ecosystem of ready-made integrations.
- **Alternative:** LangGraph, the OpenAI Agents SDK, or the Claude Agent SDK. Good for
  shipping an agent quickly, but replaying through *their* loop means depending on their
  internals.

### 2. Decorators (wrappers) instead of hooks inside the loop

- **Choice:** recording (`RecordingProvider`, `RecordingTools`), policy (`GuardedTools`) and
  replay (`CassetteProvider`, `CassetteTools`) all implement the same two interfaces and wrap
  each other.
- **Why:** the loop never changes for a new feature, and features compose:
  `Recorder(Gate(Registry))` for a live run, `Recorder(Cassette → live)` for a fork.
- **Cost:** a call goes through several layers, so stack traces are deeper, and the order of
  wrapping matters (the recorder must sit *outside* the gate to log policy decisions with
  their calls).
- **Alternative:** callback hooks in the loop (`on_before_tool`...). Simpler at first, but the
  loop accumulates special cases and features can't swap the provider out entirely, which
  replay needs.

### 3. Provider-neutral types with opaque provider blocks

- **Choice:** frozen Pydantic types for messages; content the harness doesn't interpret
  (Claude thinking blocks) travels as `ProviderBlock` and only goes back to the provider that
  made it.
- **Why:** one loop for every model, exact JSON serialization for recording, and immutability
  so hashes can be trusted.
- **Cost:** the lowest common denominator. Provider-specific features (server tools, citations)
  need explicit support or pass through as opaque blocks.
- **Alternative:** use one vendor's SDK types everywhere. Less code, but everything becomes
  tied to that vendor.

## Recording and replay

### 4. Event sourcing: an append-only log as the source of truth

- **Choice:** JSONL events, appended and flushed one by one, plus a SQLite summary table.
- **Why:** history is kept, crashes leave a readable log, and every feature (replay, diff,
  viewer, OTel, MCP) reads from one place.
- **Cost:** reading a run means replaying its events. Two stores must stay consistent (the
  SQLite row can say `running` after a crash). Logs grow with run length.
- **Alternative:** a database of current state. Easy queries, but no exact history to replay.

### 5. Store only new messages per request

- **Choice:** `llm.request` stores the messages added since the previous request (`reset: true`
  after compaction).
- **Why:** linear instead of quadratic log size: a 50-step run doesn't store the conversation
  50 times.
- **Cost:** you can't read one request in isolation; you rebuild it by concatenation (the
  `Cassette` does this).
- **Alternative:** store full requests. Simpler, much bigger.

### 6. Hash requests and replay through the real loop

- **Choice:** one `fingerprint_request()` (SHA-256 of canonical, redacted JSON), shared by the
  recorder and the replayer. Replay mocks only the model and the tools.
- **Why:** turns every recording into a regression test of the code that builds
  conversations, with an exact explanation of the first difference.
- **Cost:** strict replay is *brittle by design*: any intended change (rewording the prompt)
  breaks the committed fixtures until they're re-recorded. Lenient mode exists for exploring.
- **Alternative:** compare only final outcomes. Less brittle, but it can't tell you *where*
  behavior changed.

### 7. Git snapshots of the workspace before every step

- **Choice:** a separate bare git repo per run; commit before each step and at the end.
- **Why:** forks need the files *as they were at step N*. Git is content-addressed, so
  unchanged files cost nothing, and diffs between steps come for free (the Files view).
- **Cost:** needs git installed; a commit per step adds a little time on big repos; snapshots
  use disk until cleaned up.
- **Alternative:** record every file write from the tools. That misses changes made by shell
  commands (`sed -i`, code generators, test caches), so it isn't reliable.

### 8. Redact before writing, and hash the redacted form

- **Choice:** secrets and the home path are replaced *before* events touch disk; fingerprints
  are computed on the redacted request.
- **Why:** logs are safe to share, and replay can match hashes because it only ever sees
  redacted data.
- **Cost:** redaction is pattern-based, so an unusual secret format can slip through. Recorded
  paths need `~` expanded when read back (a real bug once).
- **Alternative:** encrypt logs. Protects storage, but then logs can't be shared or committed as
  fixtures.

## Safety

### 9. The sandbox is the boundary; the policy is a guardrail

- **Choice:** say clearly that shell allow/deny rules guard against *mistakes*, and put real
  isolation in the sandbox (workspace copy, Docker with no network and no capabilities).
- **Why:** shell commands can't be fully analyzed statically (`python -c` can do anything).
  Pretending the parser is a security boundary would be dishonest and dangerous.
- **Cost:** the default `workdir` mode protects your files but not your machine; real isolation
  needs Docker.
- **Alternative:** a full VM or microVM (Firecracker) per run. Stronger, much heavier for a
  local developer tool.

### 10. Errors become results; blocked calls explain themselves

- **Choice:** tool failures and policy blocks come back to the model as error results with a
  reason ("Blocked by policy: ... Do not retry").
- **Why:** the model can adapt, and runs don't die on a missing file.
- **Cost:** a confused model can spend steps on errors; budgets cap that.
- **Alternative:** raise and stop the run. Safer in theory, but far less useful.

## Context

### 11. Compaction shaped for append-only histories

- **Choice:** the summary replaces *all* older turns; kept turns lose thinking blocks; then the
  history is append-only again. Compaction decisions are recorded and replayed.
- **Why:** current Claude models validate history around signed thinking blocks. Editing the
  middle of a history breaks that. Recording the decision keeps replays exact.
- **Cost:** a summary loses detail, and the summary call costs tokens. Kept turns lose their
  visible reasoning.
- **Alternative:** a sliding window (drop the oldest turns). Free, but forgets the goal's
  context, and still breaks the thinking-block rules.

## Evals

### 12. Deterministic checks first, the LLM judge second

- **Choice:** every task needs a deterministic check; the judge can only add a bar.
- **Why:** judges are noisy and can be fooled. Tests and file checks are reproducible.
- **Cost:** some qualities (readability) can only be judged, and judging costs money.
- **Alternative:** judge-only grading. Flexible, but scores drift with the judge.

### 13. A benchmark that tests itself

- **Choice:** every task has a reference solution; CI proves each one fails untouched and
  passes when solved, with no model involved.
- **Why:** a broken task silently corrupts every number built on it.
- **Cost:** writing a solution for every task takes time.
- **Alternative:** trust that tasks are right. That's how benchmarks end up with
  unsolvable or trivially passable tasks.

### 14. A regression gate with a threshold, on a cheap subset

- **Choice:** PRs touching agent code run 5 smoke tasks and fail if the pass rate drops more than
  5 points below the baseline's rate on the same tasks.
- **Why:** cheap enough to run on every relevant PR (a few cents), and tolerant of noise.
- **Cost:** a 5-task subset can miss regressions in other areas, and a small drop on a hard task
  can hide inside the tolerance. The full benchmark is for releases.
- **Alternative:** the full suite with several trials on every PR. More reliable, much slower
  and more expensive.

## Engineering

### 15. Industry-grade Python as a feature

- **Choice:** `mypy --strict`, ruff with many rule sets (security, async, docstrings), a 90%
  coverage gate, frozen Pydantic models, pre-commit, Dependabot, actions pinned to commit SHAs,
  trusted publishing to PyPI (no stored token), a clean-environment wheel smoke test.
- **Why:** an agent harness runs commands on your machine. Correctness and supply-chain safety
  matter, and the code should be easy to review.
- **Cost:** slower to write; strict typing sometimes needs extra annotations.

## What I'd do differently or next

- **Prompt caching** on the stable prefix: the biggest cost win for long runs.
- **Harder benchmark tasks**, so the benchmark ranks strong models instead of only gating
  regressions.
- **Sequence alignment in diff** for comparing unrelated runs (step alignment is right for
  forks).
- **Streaming in the viewer** instead of polling, if runs get long or multi-user.
- **A stronger default sandbox** (rootless containers or microVMs) so isolation doesn't depend
  on remembering `--sandbox docker`.
