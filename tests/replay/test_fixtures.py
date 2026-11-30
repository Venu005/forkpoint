"""Forkpoint tests itself with replay.

Each file in tests/fixtures/runs/ is a run recorded through the real recorder. Replaying
them strictly feeds the recorded responses through today's agent loop and checks every
request fingerprint. If a change alters how the loop builds conversations, these tests
fail on purpose; re-record with `uv run python scripts/record_fixtures.py` only when the
change is intended.
"""

from pathlib import Path

import pytest

from forkpoint.record.events import Event
from forkpoint.replay.cassette import Cassette
from forkpoint.replay.replayer import replay_events

FIXTURES = sorted((Path(__file__).parents[1] / "fixtures" / "runs").glob("*.jsonl"))


def load(path: Path) -> list[Event]:
    return [Event.model_validate_json(line) for line in path.read_text().splitlines() if line]


def test_fixtures_exist() -> None:
    assert len(FIXTURES) >= 5


@pytest.mark.parametrize("path", FIXTURES, ids=[p.stem for p in FIXTURES])
async def test_fixture_replays_identically(path: Path) -> None:
    report = await replay_events(load(path), strict=True)
    assert report.identical, f"{path.name}: {report.summary}\n{report.mismatch}"
    assert not report.warnings


async def test_expected_outcomes() -> None:
    outcomes = {p.stem: (await replay_events(load(p))).replayed_stop for p in FIXTURES}
    assert outcomes["calculator"] == "completed"
    assert outcomes["demo-repo-fix"] == "completed"
    assert outcomes["parallel-with-denial"] == "completed"
    assert outcomes["provider-error"] == "error"
    assert outcomes["cost-budget"] == "max_cost"
    assert outcomes["compaction"] == "completed"


async def test_compaction_fixture_really_compacts() -> None:
    cassette = Cassette.from_events(load(next(p for p in FIXTURES if p.stem == "compaction")))
    assert cassette.compaction_steps == {3, 4, 5}
    assert len(cassette.compactions) == 3
