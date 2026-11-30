# M0 Repo Foundations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A clean Python package with a `forkpoint` CLI skeleton, config loading, dev tooling and green CI.

**Architecture:** `uv`-managed src-layout package. `forkpoint.cli` is a `typer` app with every v1 command stubbed. `forkpoint.config` loads settings from `~/.forkpoint/config.toml` plus env vars with `pydantic-settings`.

**Tech Stack:** Python ≥3.12, uv, typer, pydantic v2, pydantic-settings, ruff, mypy, pytest, pre-commit, GitHub Actions.

**Spec:** [../../specs/2026-11-30-forkpoint-design.md](../../specs/2026-11-30-forkpoint-design.md), tasks M0.1–M0.7 in [../../tasks.md](../../tasks.md)

## Global Constraints
- `requires-python = ">=3.12"`; CI tests 3.12 and 3.14.
- Licence: MIT.
- Distribution name `forkpoint` (originally planned as `rewind-agent`; renamed in M9); import package `forkpoint`; console script `forkpoint`.
- `mypy --strict` on `src/`; ruff lint + format.
- Default model: `claude-sonnet-5-5`.
- Env vars: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `OLLAMA_HOST`; Forkpoint's own settings use the `FORKPOINT_` prefix.

## Review Focus
1. No `~/.forkpoint/config.toml` → defaults load, no error.
2. Malformed TOML → a clear one-line error, not a traceback.
3. `FORKPOINT_HOME` points config and data at another directory (tests rely on this).
4. API keys never appear in `repr()` / printed settings (`SecretStr`).
5. Env vars override values from the TOML file.

---

### Task 1: Package scaffold
**Files:** Create `pyproject.toml`, `.python-version`, `LICENSE`, `.gitignore`, `src/forkpoint/__init__.py`, `src/forkpoint/py.typed`.
- [ ] `__version__ = "0.0.1"` in `forkpoint/__init__.py`.
- [ ] `uv sync` succeeds; `uv run python -c "import forkpoint"` works.

### Task 2: Dev tooling
**Files:** `pyproject.toml` (`[tool.ruff]`, `[tool.mypy]`, `[tool.pytest.ini_options]`, dev dependency group), `.pre-commit-config.yaml`.
- [ ] `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest` all pass.

### Task 3: CLI skeleton
**Files:** `src/forkpoint/cli.py`, `tests/test_cli.py`.
**Produces:** `forkpoint.cli:app` (typer.Typer); commands `run, runs, show, replay, fork, diff, eval, export, mcp, ui`; `--version`.
- [ ] `test_help_lists_all_commands`: every command name appears in `forkpoint --help` output.
- [ ] `test_version`: `forkpoint --version` prints `forkpoint 0.0.1`, exit 0.
- [ ] `test_stub_commands_not_implemented` (parametrised): each stub prints `not implemented yet` and exits 1.

### Task 4: Config loading
**Files:** `src/forkpoint/config.py`, `tests/test_config.py`.
**Produces:** `Settings` (pydantic-settings) with `home: Path`, `default_model: str`, `anthropic_api_key: SecretStr | None`, `openai_api_key: SecretStr | None`, `ollama_host: str = "http://localhost:11434"`; `load_settings() -> Settings`; `ConfigError(Exception)`.
- [ ] `test_defaults_without_file`, `test_toml_values_loaded`, `test_env_overrides_toml`, `test_forkpoint_home_env`, `test_secrets_hidden_in_repr`, `test_malformed_toml_raises_config_error`.
- [ ] CLI turns `ConfigError` into a one-line error with exit code 2.

### Task 5: CI + docs
**Files:** `.github/workflows/ci.yml`, `CONTRIBUTING.md`, `ARCHITECTURE.md`.
- [ ] CI runs lint, format check, mypy and pytest on 3.12 and 3.14 using `astral-sh/setup-uv`.
