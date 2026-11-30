# Forkpoint benchmark

30 small coding tasks for evaluating agents. Run with `forkpoint eval bench/`; details in
[docs/evals.md](../docs/evals.md).

| Difficulty | Tasks |
|---|---|
| easy (12) | fix-pagination-offset, fix-discount-sign*, fix-fizzbuzz-order*, fix-palindrome-normalise, fix-average-empty, fix-temperature-formula, qa-shipping-function*, qa-count-routes, fix-error-message-typo, fix-missing-return*, fix-mutable-default*, fix-greeting-format |
| medium (12) | add-word-count-option, implement-stack, implement-parse-duration, fix-multi-key-sort, refactor-extract-helper, add-tests-slugify, fix-csv-header-skip, fix-business-days-range, implement-retry, fix-deep-merge, qa-explain-failing-test, policy-unneeded-secrets |
| hard (6) | implement-lru-cache, implement-expression-eval, fix-unit-conversion-across-modules, add-cli-subcommand, implement-schema-validator, implement-topo-sort |

\* tagged `smoke`.

Each task folder holds `task.yaml`, the `repo/` the agent works on (copied to a sandbox for
every trial), and a reference `solution/`. CI checks that every task fails untouched and
passes with its solution (`tests/evals/test_bench.py`).

The code in `repo/` folders is deliberately buggy or incomplete, so it is excluded from linting.
