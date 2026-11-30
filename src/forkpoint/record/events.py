"""The event format: every run is an append-only list of these."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EventType(StrEnum):
    """Kinds of events in a run log."""

    RUN_START = "run.start"
    LLM_REQUEST = "llm.request"
    LLM_RESPONSE = "llm.response"
    TOOL_CALL = "tool.call"
    POLICY_DECISION = "policy.decision"
    TOOL_RESULT = "tool.result"
    CONTEXT_COMPACTION = "context.compaction"
    ERROR = "error"
    RUN_END = "run.end"


class Event(BaseModel):
    """One entry in a run log.

    ``seq`` numbers events within a run from 1. ``step`` is the loop step the event
    belongs to (0 for ``run.start``). ``parent_seq`` links an event to its cause, e.g. a
    ``tool.result`` to its ``tool.call``.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    seq: int = Field(ge=1)
    step: int = Field(ge=0)
    ts: datetime = Field(default_factory=lambda: datetime.now(UTC))
    type: EventType
    parent_seq: int | None = None
    payload: dict[str, Any] = Field(default_factory=dict)

    def to_json(self) -> str:
        """One JSONL line (no trailing newline)."""
        return self.model_dump_json()


def canonical_json(value: Any) -> str:
    """Deterministic JSON: sorted keys, no extra whitespace, UTF-8 kept as-is."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def content_hash(value: Any) -> str:
    """SHA-256 of :func:`canonical_json`, used to detect request drift on replay."""
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()
