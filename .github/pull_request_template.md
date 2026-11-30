## What and why

<!-- What does this change, and why? Link the issue or task id (e.g. M6.3). -->

## Checks

- [ ] Tests added or updated; `uv run pytest` passes
- [ ] `uv run ruff check . && uv run ruff format --check . && uv run mypy` pass
- [ ] Viewer changes: `npm --prefix ui/web test` and `npm --prefix ui/web run typecheck` pass
- [ ] Docs and `CHANGELOG.md` updated if behaviour changed
- [ ] If the loop's conversations changed on purpose: fixtures re-recorded with `uv run python scripts/record_fixtures.py`
