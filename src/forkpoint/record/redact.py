"""Removing secrets from everything before it is written to disk."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

REDACTED = "[REDACTED]"
_MIN_SECRET_LENGTH = 8
_SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)", re.IGNORECASE)

# Well-known credential formats.
SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}"),                    # Anthropic
    re.compile(r"sk-(?:proj-)?[A-Za-z0-9_\-]{20,}"),              # OpenAI
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),                    # GitHub tokens
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),                  # GitHub fine-grained
    re.compile(r"AKIA[0-9A-Z]{16}"),                              # AWS access key id
    re.compile(r"xox[abposr]-[A-Za-z0-9\-]{10,}"),                # Slack
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
)  # fmt: skip


def local_path(recorded: str) -> Path:
    """A path read back from a recording, usable on this machine.

    The redactor writes the home folder as ``~`` so logs don't reveal usernames;
    ``Path`` doesn't expand ``~`` by itself, so every reader of a recorded path
    must go through here.
    """
    return Path(recorded).expanduser()


class Redactor:
    """Replaces known secret values and secret-looking strings with ``[REDACTED]``."""

    def __init__(
        self, secrets: Iterable[str] = (), replacements: Mapping[str, str] | None = None
    ) -> None:
        """Redact the exact ``secrets`` given, plus :data:`SECRET_PATTERNS`.

        ``replacements`` maps other text to substitutes, e.g. the home directory to ``~``
        so shared traces don't reveal usernames.
        """
        # Longest first, so a secret containing another is replaced whole.
        self._secrets = sorted(
            {s for s in secrets if len(s) >= _MIN_SECRET_LENGTH}, key=len, reverse=True
        )
        self._replacements = sorted(
            ((old, new) for old, new in (replacements or {}).items() if len(old) > 1),
            key=lambda item: len(item[0]),
            reverse=True,
        )

    @classmethod
    def from_environment(
        cls, extra: Iterable[str] = (), environ: Mapping[str, str] | None = None
    ) -> Redactor:
        """Collect secret-looking env vars (``*_KEY``, ``*TOKEN*``...); home dir becomes ``~``."""
        env = os.environ if environ is None else environ
        found = [value for name, value in env.items() if _SECRET_NAME.search(name)]
        home = env.get("HOME") or str(Path.home())
        return cls([*found, *extra], replacements={home: "~"})

    def redact_text(self, text: str) -> str:
        """Redact one string."""
        for secret in self._secrets:
            if secret in text:
                text = text.replace(secret, REDACTED)
        for pattern in SECRET_PATTERNS:
            text = pattern.sub(REDACTED, text)
        for old, new in self._replacements:
            text = text.replace(old, new)
        return text

    def redact(self, value: Any) -> Any:
        """Redact every string inside a JSON-like value (dict keys are left alone)."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            return {key: self.redact(item) for key, item in value.items()}
        if isinstance(value, list | tuple):
            return [self.redact(item) for item in value]
        return value
