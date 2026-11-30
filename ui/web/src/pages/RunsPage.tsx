import { useState } from "react";

import { api } from "../api";
import { ErrorNote, Loading, RunLink, Status } from "../components/ui";
import { duration, money, relativeTime, shortId, tokens } from "../format";
import { useLoad } from "../hooks";

const STATUSES = ["", "completed", "running", "error", "crashed", "max_steps", "max_cost", "max_time"];

export function RunsPage() {
  const [status, setStatus] = useState("");
  const [model, setModel] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const runs = useLoad(() => api.runs(status, model), `${status}|${model}`, { pollMs: 5000 });

  const toggle = (id: string) =>
    setSelected((current) =>
      current.includes(id) ? current.filter((x) => x !== id) : [...current, id].slice(-2),
    );
  const [first, second] = selected;

  return (
    <section>
      <div className="page-head">
        <h1>Runs</h1>
        <div className="toolbar">
          <select aria-label="Status filter" value={status} onChange={(e) => setStatus(e.target.value)}>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s ? s.replace(/_/g, " ") : "any status"}
              </option>
            ))}
          </select>
          <input
            aria-label="Model filter"
            placeholder="model contains…"
            value={model}
            onChange={(e) => setModel(e.target.value)}
          />
          <a
            className={`button ${first && second ? "" : "button-disabled"}`}
            aria-disabled={!(first && second)}
            href={
              first && second
                ? `#/diff?a=${encodeURIComponent(first)}&b=${encodeURIComponent(second)}`
                : undefined
            }
          >
            Compare selected ({selected.length}/2)
          </a>
        </div>
      </div>

      {runs.error && <ErrorNote message={runs.error} />}
      {runs.loading && !runs.data && <Loading />}
      {runs.data && runs.data.length === 0 && (
        <div className="empty">
          <p>No runs yet.</p>
          <p className="muted">
            Try <code>forkpoint run "fix the tests" --repo examples/demo-repo</code>
          </p>
        </div>
      )}
      {runs.data && runs.data.length > 0 && (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th aria-label="select" />
                <th>Run</th>
                <th>Task</th>
                <th>Model</th>
                <th>Status</th>
                <th className="num">Steps</th>
                <th className="num">Tokens</th>
                <th className="num">Cost</th>
                <th className="num">Time</th>
                <th>Started</th>
              </tr>
            </thead>
            <tbody>
              {runs.data.map((run) => (
                <tr key={run.id} className={selected.includes(run.id) ? "row-selected" : undefined}>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={`select ${run.id}`}
                      checked={selected.includes(run.id)}
                      onChange={() => toggle(run.id)}
                    />
                  </td>
                  <td>
                    <RunLink id={run.id}>{shortId(run.id)}</RunLink>
                    {run.parent_run_id && (
                      <span
                        className="muted small"
                        title={`fork of ${run.parent_run_id} at step ${run.fork_step}`}
                      >
                        {" "}
                        ⑂
                      </span>
                    )}
                  </td>
                  <td className="task-cell" title={run.task}>
                    {run.task}
                  </td>
                  <td className="mono small">{run.model}</td>
                  <td>
                    <Status status={run.status} />
                  </td>
                  <td className="num">{run.steps}</td>
                  <td className="num">{tokens(run.total_tokens)}</td>
                  <td className="num">{money(run.cost_usd)}</td>
                  <td className="num">{duration(run.duration_s)}</td>
                  <td className="muted small" title={run.created_at}>
                    {relativeTime(run.created_at)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
