# Contributing to Rewind

Thanks for your interest! Rewind is early (pre-alpha), so issues and ideas are as welcome as code.

## Setup

You need [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Venu005/rewind.git
cd rewind
uv sync
uv run pre-commit install
```

## Checks

All of these run in CI and must pass:

```bash
uv run ruff check .          # lint
uv run ruff format --check . # formatting
uv run mypy                  # strict type-check of src/
uv run pytest                # tests (no network, no API keys needed)
```

Tests never call real LLM APIs. Anything that does is marked `@pytest.mark.live` and is skipped in CI.

## Workflow

- Work is tracked by milestone in [docs/tasks.md](docs/tasks.md). Reference task ids (e.g. `M2.3`) in commits and PRs.
- Write the test first, keep PRs small, and update docs when behaviour changes.
- Design decisions live in [docs/specs/](docs/specs/). Propose bigger changes in an issue first.
