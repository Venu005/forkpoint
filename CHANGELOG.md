# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- M1: provider-neutral agent loop (`run_agent`) with parallel tool calls, step limits and cost tracking.
- M1: Anthropic, OpenAI and Ollama providers; `provider:model` routing; built-in Claude prices.
- M1: `@tool` decorator that builds JSON schemas from type hints and docstrings; `ToolRegistry`.
- M1: `rewind run` with demo `calculator` and `current_time` tools.
- M0: package scaffold, `rewind` CLI skeleton, settings loading, CI.
