from datetime import datetime
from pathlib import Path

import pytest

from forkpoint.record.events import Event, EventType, canonical_json, content_hash
from forkpoint.record.redact import REDACTED, Redactor, local_path


def test_event_round_trips_through_json() -> None:
    event = Event(run_id="r1", seq=1, step=0, type=EventType.RUN_START, payload={"task": "x"})
    restored = Event.model_validate_json(event.to_json())
    assert restored == event
    assert isinstance(restored.ts, datetime)
    assert restored.ts.tzinfo is not None


def test_canonical_json_and_hash_are_order_independent() -> None:
    assert canonical_json({"b": 1, "a": "é"}) == '{"a":"é","b":1}'
    assert content_hash({"a": 1, "b": 2}) == content_hash({"b": 2, "a": 1})
    assert content_hash({"a": 1}) != content_hash({"a": 2})
    assert len(content_hash({})) == 64


def test_redacts_known_values_and_patterns() -> None:
    redactor = Redactor(["my-custom-secret-value", "short"])
    data = {
        "text": "key=my-custom-secret-value and sk-ant-api03-abcdefghijklmnop",
        "nested": ["ghp_abcdefghijklmnopqrstuvwx", {"aws": "AKIAABCDEFGHIJKLMNOP"}],
        "count": 3,
        "short": "short",  # below minimum length, left alone
        "pem": "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----",
    }
    out = redactor.redact(data)
    assert out["text"] == f"key={REDACTED} and {REDACTED}"
    assert out["nested"] == [REDACTED, {"aws": REDACTED}]
    assert out["count"] == 3
    assert out["short"] == "short"
    assert out["pem"] == REDACTED


def test_from_environment_picks_secret_named_vars() -> None:
    env = {
        "ANTHROPIC_API_KEY": "plain-value-not-matching-patterns",
        "GITHUB_TOKEN": "another-plain-token-value",
        "EDITOR": "/usr/local/bin/some-editor",
    }
    redactor = Redactor.from_environment(environ=env)
    assert redactor.redact_text("a plain-value-not-matching-patterns b") == f"a {REDACTED} b"
    assert redactor.redact_text("another-plain-token-value") == REDACTED
    assert redactor.redact_text("/usr/local/bin/some-editor") == "/usr/local/bin/some-editor"


def test_home_directory_becomes_tilde() -> None:
    redactor = Redactor.from_environment(environ={"HOME": "/Users/alice"})
    assert redactor.redact_text("/Users/alice/project/.venv/x.py:3") == "~/project/.venv/x.py:3"
    assert Redactor(replacements={"/": "x"}).redact_text("/a") == "/a"  # 1-char keys ignored


def test_longer_secret_wins_over_contained_one() -> None:
    redactor = Redactor(["abcdefgh", "abcdefgh-ijklmnop"])
    assert redactor.redact_text("abcdefgh-ijklmnop") == REDACTED


def test_local_path_expands_the_redacted_home(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", "/Users/alice")
    assert local_path("~/.forkpoint/sandboxes/x") == Path("/Users/alice/.forkpoint/sandboxes/x")
    assert local_path("/abs/path") == Path("/abs/path")
