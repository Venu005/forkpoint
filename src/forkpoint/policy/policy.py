"""The policy engine: decides whether a tool call is allowed, needs approval, or is denied."""

from __future__ import annotations

import fnmatch
import os
import shlex
from dataclasses import dataclass
from importlib import resources
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from forkpoint.errors import ConfigError

if TYPE_CHECKING:
    from forkpoint.models import ToolCall

Action = Literal["allow", "ask", "deny"]

_OPERATORS = frozenset(";&|()")
_REDIRECT_CHARS = frozenset("<>&")
_NESTED_SHELLS = frozenset({"sh", "bash", "zsh", "dash"})
_PATH_ARGUMENTS = ("path",)


@dataclass(frozen=True)
class Decision:
    """The policy's verdict on one tool call."""

    action: Action
    reason: str


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class PathRules(_Strict):
    """Paths file tools may not touch."""

    deny: tuple[str, ...] = ()


class ShellRules(_Strict):
    """Command prefixes that are auto-allowed or always denied."""

    allow: tuple[str, ...] = ()
    deny: tuple[str, ...] = ()


@dataclass(frozen=True)
class ParsedCommand:
    """A shell command split into simple commands.

    ``segments`` is ``None`` when the command could not be parsed safely.
    """

    segments: tuple[tuple[str, ...], ...] | None
    has_redirect: bool = False
    has_substitution: bool = False


def parse_command(command: str) -> ParsedCommand:
    """Split ``command`` on ``; && || |`` into argument lists, dropping ``VAR=x`` prefixes."""
    substitution = "$(" in command or "`" in command
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()<>")
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:  # unbalanced quotes
        return ParsedCommand(None, has_substitution=substitution)

    segments: list[tuple[str, ...]] = []
    current: list[str] = []
    redirect = False
    for token in tokens:
        if token and set(token) <= _REDIRECT_CHARS and ("<" in token or ">" in token):
            redirect = True
            continue
        if token and set(token) <= _OPERATORS:
            if current:
                segments.append(tuple(current))
            current = []
            continue
        if not current and "=" in token and not token.startswith("="):
            continue  # leading environment assignment, e.g. FOO=1 pytest
        current.append(token)
    if current:
        segments.append(tuple(current))
    return ParsedCommand(tuple(segments), has_redirect=redirect, has_substitution=substitution)


def _matches_prefix(segment: tuple[str, ...], rule: str) -> bool:
    rule_tokens = shlex.split(rule)
    if not rule_tokens or len(segment) < len(rule_tokens):
        return False
    program = PurePosixPath(segment[0]).name  # /usr/bin/git -> git
    candidate = (program, *segment[1:])
    return all(
        fnmatch.fnmatchcase(arg, pattern)
        for arg, pattern in zip(candidate, rule_tokens, strict=False)
    )


def _nested_scripts(segment: tuple[str, ...]) -> list[str]:
    """Scripts passed to ``sh -c "..."`` style invocations."""
    if PurePosixPath(segment[0]).name in _NESTED_SHELLS and "-c" in segment:
        index = segment.index("-c")
        if index + 1 < len(segment):
            return [segment[index + 1]]
    return []


class Policy(_Strict):
    """Rules for tool calls. Load with :meth:`load` or :meth:`builtin`."""

    default: Action = "ask"
    tools: dict[str, Action] = Field(default_factory=dict)
    paths: PathRules = PathRules()
    shell: ShellRules = ShellRules()

    @classmethod
    def from_yaml(cls, text: str, source: str = "<policy>") -> Policy:
        """Parse a policy from YAML text.

        Raises:
            ConfigError: The YAML is invalid or does not match the policy schema.
        """
        try:
            data = yaml.safe_load(text) or {}
            return cls.model_validate(data)
        except yaml.YAMLError as exc:
            raise ConfigError(f"{source} is not valid YAML: {exc}") from exc
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
            )
            raise ConfigError(f"{source} is not a valid policy: {problems}") from exc

    @classmethod
    def load(cls, path: Path) -> Policy:
        """Load a policy file."""
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ConfigError(f"cannot read policy file {path}: {exc}") from exc
        return cls.from_yaml(text, str(path))

    @classmethod
    def builtin(cls) -> Policy:
        """The built-in policy shipped with Forkpoint."""
        text = resources.files("forkpoint.policy").joinpath("default_policy.yaml").read_text()
        return cls.from_yaml(text, "default policy")

    # -- decisions ---------------------------------------------------------------

    def decide(self, call: ToolCall) -> Decision:
        """Decide what happens to ``call``."""
        level = self._tool_level(call.name)
        if level == "deny":
            return Decision("deny", f"the policy denies the {call.name} tool")

        for key in _PATH_ARGUMENTS:
            value = call.arguments.get(key)
            if isinstance(value, str) and (rule := self._denied_path(value)):
                return Decision("deny", f"{value!r} matches protected path rule {rule!r}")

        command = call.arguments.get("command")
        if call.name == "run_shell" and isinstance(command, str):
            return self._decide_shell(command, level)

        reason = "allowed by policy" if level == "allow" else f"{call.name} needs approval"
        return Decision(level, reason)

    def _tool_level(self, name: str) -> Action:
        """Exact tool names win; then glob patterns such as ``github__*``; then the default."""
        if name in self.tools:
            return self.tools[name]
        for pattern, level in self.tools.items():
            if any(c in pattern for c in "*?[") and fnmatch.fnmatchcase(name, pattern):
                return level
        return self.default

    def _denied_path(self, raw: str) -> str | None:
        normalised = os.path.normpath(raw).replace(os.sep, "/").lstrip("/")
        name = PurePosixPath(normalised).name
        for rule in self.paths.deny:
            if fnmatch.fnmatchcase(normalised, rule) or fnmatch.fnmatchcase(name, rule):
                return rule
        return None

    def _denied_command(self, command: str, depth: int = 0) -> str | None:
        parsed = parse_command(command)
        for segment in parsed.segments or ():
            for rule in self.shell.deny:
                if _matches_prefix(segment, rule):
                    return rule
            if depth < 3:
                for script in _nested_scripts(segment):
                    if nested_rule := self._denied_command(script, depth + 1):
                        return nested_rule
        return None

    def _decide_shell(self, command: str, level: Action) -> Decision:
        if rule := self._denied_command(command):
            return Decision("deny", f"command matches denied rule {rule!r}")
        parsed = parse_command(command)
        if parsed.segments is None:
            return Decision("ask", "command could not be parsed safely")
        auto_allowed = (
            bool(parsed.segments)
            and not parsed.has_redirect
            and not parsed.has_substitution
            and all(
                any(_matches_prefix(seg, rule) for rule in self.shell.allow)
                and not _nested_scripts(seg)
                for seg in parsed.segments
            )
        )
        if auto_allowed:
            return Decision("allow", "command matches the shell allowlist")
        if level == "allow":
            return Decision("allow", "allowed by policy")
        return Decision("ask", "shell command needs approval")
