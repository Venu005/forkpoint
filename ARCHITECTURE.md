# Architecture

The full design is in [docs/specs/2026-11-30-rewind-design.md](docs/specs/2026-11-30-rewind-design.md). This file tracks what actually exists in the code.

## Today (M1)

```
rewind run "task" ──▶ cli ──▶ loop.run_agent ──▶ Provider.complete ──▶ Anthropic / OpenAI / Ollama
                                   │
                                   └──▶ ToolRegistry.execute (parallel) ──▶ @tool functions
```

| Module | Role |
|---|---|
| `rewind.models` | Frozen Pydantic types shared by everything: `Message`, blocks, `Usage`, `ProviderResponse`, `RunResult` |
| `rewind.loop` | `run_agent()`: ask the model, run requested tools in parallel, repeat; `RunConfig`; `LoopObserver` hooks |
| `rewind.providers` | `Provider` protocol, `parse_model()` routing (`provider:model`), `create_provider()` |
| `rewind.providers.anthropic` | Claude via the official SDK; keeps thinking blocks opaque and sends them back unchanged |
| `rewind.providers.openai` | OpenAI Chat Completions, plus `OllamaProvider` for local models |
| `rewind.providers.pricing` | Built-in Anthropic prices, `config.toml` overrides, `cost_usd()` |
| `rewind.providers.fake` | `FakeProvider` with scripted responses, for tests |
| `rewind.tools` | `@tool` decorator (schema from type hints + docstring) and `ToolRegistry` |
| `rewind.tools.demo` | Safe `calculator` and `current_time` demo tools |
| `rewind.errors` | `RewindError` hierarchy: `ConfigError`, `ProviderError`, `UnknownModelError` |
| `rewind.cli` | Typer app; `run` works, other commands are stubs naming their milestone |
| `rewind.config` | `Settings` from env vars > `$REWIND_HOME/config.toml` > defaults |

### Design rules
- The loop never sees SDK objects; providers translate both ways.
- Tool problems (unknown tool, bad arguments, exceptions) become error results the model can read; only provider failures end a run.
- Tool specs are sorted by name so requests stay byte-stable for prompt caching.

## Planned layers

Agent loop → providers / tools / context → recorder → run store → replay, fork, diff → evals, MCP server, OTel export, viewer UI. See spec §5 for the diagram and the milestone list in [docs/tasks.md](docs/tasks.md).

## Configuration

| Setting | Env var | `config.toml` key | Default |
|---|---|---|---|
| Data directory | `REWIND_HOME` | n/a | `~/.rewind` |
| Default model | `REWIND_DEFAULT_MODEL` | `default_model` | `claude-opus-5-5` |
| Anthropic key | `ANTHROPIC_API_KEY` | `anthropic_api_key` | none |
| OpenAI key | `OPENAI_API_KEY` | `openai_api_key` | none |
| Ollama host | `OLLAMA_HOST` | `ollama_host` | `http://localhost:11434` |
| Custom prices | n/a | `[pricing."provider:model"]` with `input`, `output`, `cache_read` (USD per 1M tokens) | Anthropic built in |

Model strings: `claude-*` (Anthropic), or `anthropic:<id>`, `openai:<id>`, `ollama:<id>`.
