import { useState } from "react";

import { api, type EvalReport, type TrialResult } from "../api";
import { ErrorNote, Loading, RunLink } from "../components/ui";
import { duration, money, relativeTime, shortId } from "../format";
import { useLoad } from "../hooks";

export function EvalsPage() {
  const evals = useLoad(() => api.evals(), "evals");
  if (evals.error) return <ErrorNote message={evals.error} />;
  if (!evals.data) return <Loading />;
  return (
    <section>
      <div className="page-head">
        <h1>Eval reports</h1>
      </div>
      {evals.data.length === 0 ? (
        <div className="empty">
          <p>No eval reports yet.</p>
          <p className="muted">
            Run <code>forkpoint eval bench/ --tag smoke</code> and its report shows up here.
          </p>
        </div>
      ) : (
        <div className="cards">
          {evals.data.map((report) => (
            <a key={report.name} className="card" href={`#/evals/${encodeURIComponent(report.name)}`}>
              <div className="card-title">{report.suite}</div>
              <div className="muted small">
                {report.tasks} tasks × {report.trials} trial{report.trials === 1 ? "" : "s"} ·{" "}
                {relativeTime(report.created_at)}
              </div>
              {report.models.map((model) => (
                <div key={model} className="bar-row">
                  <span className="mono small">{model}</span>
                  <PassBar rate={report.pass_rates[model] ?? 0} />
                </div>
              ))}
            </a>
          ))}
        </div>
      )}
    </section>
  );
}

function PassBar({ rate }: { rate: number }) {
  return (
    <span className="pass-bar" title={`${rate.toFixed(1)}%`}>
      <span className="pass-fill" style={{ width: `${rate}%` }} />
      <span className="pass-label">{rate.toFixed(0)}%</span>
    </span>
  );
}

function Cell({ trials, onPick }: { trials: TrialResult[]; onPick: () => void }) {
  const passed = trials.filter((t) => t.passed).length;
  const tone = passed === trials.length ? "ok" : passed === 0 ? "bad" : "warn";
  return (
    <button type="button" className={`cell cell-${tone}`} onClick={onPick}>
      {passed}/{trials.length}
    </button>
  );
}

function TrialList({ trials }: { trials: TrialResult[] }) {
  return (
    <div className="trials">
      {trials.map((t) => {
        const failed = t.checks.find((c) => !c.passed);
        return (
          <div key={`${t.model}-${t.trial}`} className={`trial ${t.passed ? "" : "trial-failed"}`}>
            <strong>{t.passed ? "✓" : "✗"}</strong> {t.task_id} · <span className="mono">{t.model}</span> ·
            trial {t.trial} · {t.steps} steps · {money(t.cost_usd)} · {duration(t.duration_s)}
            {t.run_id && (
              <>
                {" "}
                · <RunLink id={t.run_id}>{shortId(t.run_id)}</RunLink>
              </>
            )}
            {!t.passed && (
              <div className="muted small">
                {t.failure}: {t.error ?? (failed ? `${failed.kind}: ${failed.detail}` : t.stop_reason)}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

export function EvalPage({ name }: { name: string }) {
  const report = useLoad(() => api.evalReport(name), name);
  const [picked, setPicked] = useState<TrialResult[]>();
  if (report.error) return <ErrorNote message={report.error} />;
  if (!report.data) return <Loading />;
  const r: EvalReport = report.data;
  const trialsFor = (task: string, model: string) =>
    r.results.filter((t) => t.task_id === task && t.model === model);

  return (
    <section>
      <div className="page-head">
        <h1>Eval: {r.suite}</h1>
        <span className="muted">
          {r.tasks.length} tasks × {r.trials} trial{r.trials === 1 ? "" : "s"}
        </span>
      </div>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>Model</th>
              <th>Pass rate</th>
              <th className="num">pass^{r.trials}</th>
              <th className="num">pass@{r.trials}</th>
              <th className="num">Mean cost</th>
              <th className="num">Mean steps</th>
              <th className="num">p50</th>
              <th className="num">p95</th>
              <th>Failures</th>
            </tr>
          </thead>
          <tbody>
            {r.summaries.map((s) => (
              <tr key={s.model}>
                <td className="mono small">{s.model}</td>
                <td>
                  <PassBar rate={s.pass_rate} />
                </td>
                <td className="num">{s.pass_all_k.toFixed(1)}%</td>
                <td className="num">{s.pass_any_k.toFixed(1)}%</td>
                <td className="num">{money(s.mean_cost)}</td>
                <td className="num">{s.mean_steps.toFixed(1)}</td>
                <td className="num">{duration(s.p50_s)}</td>
                <td className="num">{duration(s.p95_s)}</td>
                <td className="small">
                  {Object.entries(s.failures)
                    .map(([kind, count]) => `${kind} ${count}`)
                    .join(", ") || "none"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h2>Per task</h2>
      <div className="table-wrap">
        <table className="table grid">
          <thead>
            <tr>
              <th>Task</th>
              <th>Difficulty</th>
              {r.models.map((m) => (
                <th key={m} className="mono small">
                  {m}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {r.tasks.map((task) => (
              <tr key={task.id}>
                <td>{task.id}</td>
                <td className="muted small">{task.difficulty}</td>
                {r.models.map((m) => (
                  <td key={m}>
                    <Cell trials={trialsFor(task.id, m)} onPick={() => setPicked(trialsFor(task.id, m))} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {picked && <TrialList trials={picked} />}
    </section>
  );
}
