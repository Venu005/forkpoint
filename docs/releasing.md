# Releasing

Releases are published to PyPI by `.github/workflows/release.yml` when a GitHub release is
published. It builds the web viewer, builds the sdist and wheel, installs the wheel into a clean
environment and smoke-tests it (`scripts/smoke_test_wheel.sh`), then uploads with **trusted
publishing**. There is no PyPI token in the repository or its secrets.

## One-time setup

1. On PyPI, add a *pending trusted publisher* for the project `forkpoint`
   (Account → Publishing → Add a pending publisher):
   - Owner: `Venu005`, repository: `forkpoint` (the repo's name after renaming it on GitHub)
   - Workflow: `release.yml`
   - Environment: `pypi`
2. On GitHub, create an environment named `pypi` (Settings → Environments). Adding yourself as a
   required reviewer means every release waits for your click before uploading.

## Each release

1. Update `version` in `pyproject.toml` (the only place the version lives;
   `forkpoint.__version__` reads it from the installed package).
2. In `CHANGELOG.md`, rename `## [Unreleased]` to `## [X.Y.Z] - YYYY-MM-DD` and start a new
   empty `Unreleased` section.
3. Commit, push, and wait for CI to pass.
4. Create a GitHub release with the tag `vX.Y.Z` (it must match the version, or the workflow
   stops) and the changelog section as its notes.
5. Approve the `pypi` environment deployment if you set up a reviewer, then check
   https://pypi.org/p/forkpoint.

To test the packaging locally before releasing:

```bash
npm --prefix ui/web ci && npm --prefix ui/web run build
uv build
scripts/smoke_test_wheel.sh dist/forkpoint-*.whl
```
