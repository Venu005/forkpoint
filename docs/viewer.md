# Web viewer

```bash
forkpoint ui                 # opens http://127.0.0.1:7777/
forkpoint ui --port 8080 --no-open
```

| Page | What you see |
|---|---|
| **Runs** | Every recorded run with status, model, steps, tokens, cost and time; filter by status or model; tick two runs and **Compare**. Refreshes every few seconds. |
| **Run** | The step-by-step timeline: model replies, tool calls with arguments and results (long output collapsed), policy decisions (`deny → denied` with the rule), compaction markers with the summary, and **Files** per step (the git diff of the workspace for that step). Fork lineage links both ways. **Replay** checks the run against today's code with zero model calls. Runs still in progress update automatically. |
| **Compare** | Two runs side by side, step by step, with the first difference marked and an outcome table (result, steps, tokens, cost, time deltas). |
| **Evals** | Every `forkpoint eval` report: pass rate per model, pass^k / pass@k, cost and latency, and a task × model grid. Click a cell to see each trial and open its run. |

The viewer is read-only apart from Replay, which costs nothing. It has no authentication, so
it binds to `127.0.0.1`; passing another `--host` prints a warning.

## How it's built

- **Backend:** FastAPI (`forkpoint/ui/api.py`). JSON under `/api` (interactive docs at
  `/api/docs`). `run_view()` shapes a run's events into steps on the server, reusing the
  same trace code as the CLI, so the browser never parses the event log.
- **Frontend:** React + TypeScript + Vite in `ui/web/`, with hash routing (`#/runs/<id>`), plain
  CSS with light and dark themes, and no UI framework. About 75 KB gzipped.
- **Packaging:** `npm run build` writes into `src/forkpoint/ui/static/`, which is served by the
  Python package. The build output isn't committed: CI builds it, and the release workflow
  builds it before packaging. In a fresh checkout `forkpoint ui` serves only the API and prints
  the build command.

## Developing the frontend

```bash
cd ui/web
npm ci
npm run dev          # Vite dev server; proxies /api to `forkpoint ui --no-open` on port 7777
npm test             # Vitest + Testing Library
npm run typecheck
npm run format       # Prettier
npm run build        # into src/forkpoint/ui/static/
```
