# Architecture

The full design is in [docs/specs/2026-11-30-rewind-design.md](docs/specs/2026-11-30-rewind-design.md). This file tracks what actually exists in the code.

## Today (M0)

| Module | Role |
|---|---|
| `rewind.cli` | `typer` app; every v1 command is a stub naming the milestone that implements it |
| `rewind.config` | `Settings` loaded from env vars > `$REWIND_HOME/config.toml` > defaults |

## Planned layers

Agent loop → providers / tools / context → recorder → run store → replay, fork, diff → evals, MCP server, OTel export, viewer UI. See spec §5 for the diagram and the milestone list in [docs/tasks.md](docs/tasks.md).

## Configuration

| Setting | Env var | `config.toml` key | Default |
|---|---|---|---|
| Data directory | `REWIND_HOME` | n/a | `~/.rewind` |
| Default model | `REWIND_DEFAULT_MODEL` | `default_model` | `claude-sonnet-5-5` |
| Anthropic key | `ANTHROPIC_API_KEY` | `anthropic_api_key` | none |
| OpenAI key | `OPENAI_API_KEY` | `openai_api_key` | none |
| Ollama host | `OLLAMA_HOST` | `ollama_host` | `http://localhost:11434` |
