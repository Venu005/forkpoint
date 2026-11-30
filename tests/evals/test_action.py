"""The GitHub Action and eval workflow are well-formed and don't interpolate inputs into shell."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[2]


def test_action_inputs_reach_the_shell_only_through_env() -> None:
    action = yaml.safe_load((ROOT / "action" / "action.yml").read_text())
    assert action["runs"]["using"] == "composite"
    assert {"bench", "models", "baseline", "fail-under", "anthropic-api-key"} <= set(
        action["inputs"]
    )
    for step in action["runs"]["steps"]:
        script = step.get("run", "")
        assert not re.search(r"\$\{\{\s*(inputs|github)\.", script), step.get("name")
        uses = step.get("uses")
        if uses and not uses.startswith("./"):
            assert re.search(r"@[0-9a-f]{40}$", uses), f"{uses} must be pinned to a commit"


def test_eval_workflow_uses_the_local_action_and_skips_without_a_key() -> None:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "eval.yml").read_text())
    steps = workflow["jobs"]["eval"]["steps"]
    assert any(
        s.get("uses") == "./action" and "HAS_KEY == 'true'" in s.get("if", "") for s in steps
    )
    assert any("skipping" in s.get("run", "") for s in steps)
    assert workflow["permissions"] == {"contents": "read", "pull-requests": "write"}


def test_every_workflow_pins_third_party_actions() -> None:
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        workflow = yaml.safe_load(path.read_text())
        for name, job in workflow["jobs"].items():
            for step in job.get("steps", []):
                uses = step.get("uses")
                if uses and not uses.startswith("./"):
                    assert re.search(r"@[0-9a-f]{40}$", uses), (
                        f"{path.name}:{name}: {uses} not pinned"
                    )


def test_release_and_docs_publish_only_when_triggered() -> None:
    release = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text())
    assert list(release[True]) == ["release"]  # YAML parses the `on:` key as True
    assert release["jobs"]["publish"]["permissions"] == {"id-token": "write"}
    docs = yaml.safe_load((ROOT / ".github" / "workflows" / "docs.yml").read_text())
    assert docs["jobs"]["deploy"]["if"] == "github.event_name == 'workflow_dispatch'"
