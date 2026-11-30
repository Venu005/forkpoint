# Contributing to Forkpoint

Thanks for your interest! Forkpoint is early (pre-alpha), so issues and ideas are as welcome as code.

## Setup

You need [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Venu005/forkpoint.git
cd forkpoint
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

Tests never call real LLM APIs. Anything that does is marked `@pytest.mark.live` and is skipped by default. To run them with your own keys:

```bash
ANTHROPIC_API_KEY=... uv run pytest -m live
```

## Web viewer

The viewer lives in `ui/web/` (React + TypeScript + Vite). See [docs/viewer.md](docs/viewer.md):

```bash
cd ui/web && npm ci && npm test && npm run typecheck && npm run format:check && npm run build
```

## Docs and releases

- Docs site: `uv run --only-group docs mkdocs serve` (the build runs with `--strict` in CI).
- Releases: see [docs/releasing.md](docs/releasing.md).

## Workflow

- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/): `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`, `ci:`.
- Public functions and classes have Google-style docstrings and full type hints (`mypy --strict`).
- Coverage must stay at or above 90% (enforced by `pytest`).
- Work is tracked by milestone in [docs/tasks.md](docs/tasks.md). Reference task ids (e.g. `M2.3`) in commits and PRs.
- Write the test first, keep PRs small, and update docs when behaviour changes.
- Design decisions live in [docs/specs/](docs/specs/). Propose bigger changes in an issue first.
