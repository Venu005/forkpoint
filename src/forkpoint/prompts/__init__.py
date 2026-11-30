"""Versioned system prompts."""

from importlib import resources


def load_prompt(name: str) -> str:
    """Return the prompt stored as ``<name>.md`` in this package."""
    return resources.files(__name__).joinpath(f"{name}.md").read_text(encoding="utf-8").strip()
