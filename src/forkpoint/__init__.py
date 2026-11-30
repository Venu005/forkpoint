"""Forkpoint: an agent harness with exact replay, fork-from-any-step and regression evals."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("forkpoint")  # single source of truth: pyproject.toml
except PackageNotFoundError:  # running from a source tree that was never installed
    __version__ = "0.0.0+unknown"
