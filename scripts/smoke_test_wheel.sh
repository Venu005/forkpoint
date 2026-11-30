#!/usr/bin/env bash
# Install a built wheel into a fresh environment and check that it really works:
# the CLI runs, the viewer, default policy and prompts are bundled, and nothing
# depends on the source tree. Used by the release workflow before publishing.
set -euo pipefail

wheel="${1:?usage: scripts/smoke_test_wheel.sh dist/forkpoint-<version>-py3-none-any.whl}"
work="$(mktemp -d)"
uv venv --quiet "$work/venv"
uv pip install --quiet --python "$work/venv/bin/python" "$wheel"

cd "$work"  # away from the source tree, so imports come from the wheel
export FORKPOINT_HOME="$work/home"

"$work/venv/bin/forkpoint" --version
"$work/venv/bin/forkpoint" runs | grep -q "No runs recorded yet"
"$work/venv/bin/python" - <<'PY'
from pathlib import Path

import forkpoint
from forkpoint.policy import Policy
from forkpoint.prompts import load_prompt
from forkpoint.ui.api import STATIC_DIR

assert "site-packages" in Path(forkpoint.__file__).as_posix(), forkpoint.__file__
assert (STATIC_DIR / "index.html").is_file(), "the web viewer is not bundled in the wheel"
assert list((STATIC_DIR / "assets").glob("*.js")), "viewer assets missing"
assert Policy.builtin().tools["run_shell"] == "ask"
assert "coding agent" in load_prompt("coding_v1")
print(f"forkpoint {forkpoint.__version__}: wheel OK")
PY
