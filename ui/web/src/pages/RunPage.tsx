import { useState } from "react";

import { api, type ReplayReport, type StepView, type ToolCallView } from "../api";
import { Badge, DiffView, ErrorNote, Expandable, Loading, RunLink, Stat, Status } from "../components/ui";
import { duration, money, shortId, tokens } from "../format";
import { useLoad } from "../hooks";

function ToolCall({ call }: { call: ToolCallView }) {
  const decision = call.decision;
  const notable = decision && !(decision.action === "allow" && decision.outcome === "ran");
  return (
    <div className="tool">
      <div className="tool-head">
        <span className="tool-name">{call.name}</span>
        {notable && (
          <Badge tone={decision.outcome === "ran" ? "warn" : "bad"}>
            {decision.action} → {decision.outcome}
            {decision.approval ? ` (${decision.approval})` : ""}
          </Badge>
        )}
        {call.result?.duration_ms !== null && call.result?.duration_ms !== undefined && (
          <span className="muted small">{call.result.duration_ms} ms</span>
        )}
      </div>
      {Object.keys(call.arguments).length > 0 && (
        <Expandable text={JSON.stringify(call.arguments, null, 2)} lines={6} />
      )}
      {notable && <p className="muted small">{decision.reason}</p>}
      {call.result && (
        <Expandable text={call.result.content} lines={8} tone={call.result.is_error ? "bad" : undefined} />
      )}
    </div>
  );
}

interface FilesState {
  open: boolean;
  diff?: string | null;
  reason?: string | null;
}

/** File changes of one step, fetched the first time they're opened. */
function useStepFiles(runId: string, step: number) {
  const [state, setState] = useState<FilesState>({ open: false });
  const toggle = async () => {
    if (state.open) return setState({ ...state, open: false });
    if (state.diff === undefined && state.reason === undefined) {
      try {
        const result = await api.files(runId, step);
        return setState({ ...result, open: true });
      } catch (exc) {
        return setState({ open: true, diff: null, reason: exc instanceof Error ? exc.message : String(exc) });
      }
    }
    setState({ ...state, open: true });
  };
  return { state, toggle };
}

function Step({ runId, step, snapshots }: { runId: string; step: StepView; snapshots: boolean }) {
  const usage = step.response?.usage;
  const files = useStepFiles(runId, step.step);
  return (
    <>
      {step.compaction && (
        <div className="compaction">
          <strong>Context compacted</strong> before step {step.step}: {step.compaction.removed_messages}{" "}
          messages summarized, ~{tokens(step.compaction.before_tokens)} → ~
          {tokens(step.compaction.after_tokens)} tokens
          <Expandable text={step.compaction.summary} lines={3} mono={false} />
        </div>
      )}
      <article className="step" id={`step-${step.step}`}>
        <header className="step-head">
          <h3>Step {step.step}</h3>
          {step.response && (
            <span className="muted small">
              {step.response.duration_ms ?? "?"} ms · {tokens(usage?.input_tokens ?? 0)} in /{" "}
              {tokens(usage?.output_tokens ?? 0)} out · {step.response.finish_reason}
            </span>
          )}
          <span className="spacer" />
          {snapshots && (
            <button type="button" className="button button-small" onClick={() => void files.toggle()}>
              {files.state.open ? "Hide files" : "Files"}
            </button>
          )}
        </header>
        {files.state.open && (
          <div className="files">
            {files.state.diff !== null && files.state.diff !== undefined ? (
              <DiffView patch={files.state.diff} />
            ) : (
              <p className="muted">{files.state.reason}</p>
            )}
          </div>
        )}
        {step.error && <ErrorNote message={step.error} />}
        {step.response?.text && <Expandable text={step.response.text} lines={10} mono={false} />}
        {step.tool_calls.map((call) => (
          <ToolCall key={call.id} call={call} />
        ))}
      </article>
    </>
  );
}

function ReplayButton({ runId }: { runId: string }) {
  const [report, setReport] = useState<ReplayReport>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const replay = async () => {
    setBusy(true);
    setError(undefined);
    try {
      setReport(await api.replay(runId));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="replay">
      <button type="button" className="button" onClick={() => void replay()} disabled={busy}>
        {busy ? "Replaying…" : "Replay (0 model calls)"}
      </button>
      {error && <ErrorNote message={error} />}
      {report && (
        <div className={`note ${report.identical ? "note-ok" : "note-bad"}`} role="status">
          <strong>{report.identical ? "✓ Identical" : "✗ Different"}</strong> —{" "}
          {report.summary.replace(/^identical: /, "")}
          {report.mismatch && <pre className="pre">{report.mismatch}</pre>}
        </div>
      )}
    </div>
  );
}

export function RunPage({ id }: { id: string }) {
  const run = useLoad(() => api.run(id), id, {
    pollMs: 2000,
    shouldPoll: (detail) => detail.summary.status === "running",
  });
  if (run.error) return <ErrorNote message={run.error} />;
  if (!run.data) return <Loading />;
  const { summary, view, children } = run.data;
  const lastReply = view.steps.at(-1)?.response?.text;

  return (
    <section>
      <div className="page-head">
        <div>
          <p className="muted small mono">{summary.id}</p>
          <h1 className="task-title">{view.task}</h1>
        </div>
        <Status status={summary.status} />
      </div>

      <div className="stats">
        <Stat label="Model" value={<span className="mono">{summary.model}</span>} />
        <Stat label="Steps" value={summary.steps} />
        <Stat label="Tokens" value={tokens(summary.total_tokens)} />
        <Stat label="Cost" value={money(summary.cost_usd)} />
        <Stat label="Time" value={duration(summary.duration_s)} />
        <Stat label="Sandbox" value={view.sandbox ?? "none"} />
      </div>

      {(view.parent_run_id || children.length > 0) && (
        <div className="lineage">
          {view.parent_run_id && (
            <p>
              Fork of <RunLink id={view.parent_run_id}>{shortId(view.parent_run_id)}</RunLink> at step{" "}
              {view.fork_step} ·{" "}
              <a
                href={`#/diff?a=${encodeURIComponent(view.parent_run_id)}&b=${encodeURIComponent(summary.id)}`}
              >
                compare
              </a>
            </p>
          )}
          {children.length > 0 && (
            <p>
              Forks:{" "}
              {children.map((child, index) => (
                <span key={child.id}>
                  {index > 0 && ", "}
                  <RunLink id={child.id}>{shortId(child.id)}</RunLink> (step {child.fork_step})
                </span>
              ))}
            </p>
          )}
        </div>
      )}

      <ReplayButton runId={summary.id} />

      <div className="timeline">
        {view.steps.map((step) => (
          <Step key={step.step} runId={summary.id} step={step} snapshots={view.snapshots} />
        ))}
      </div>

      {view.end ? (
        <div className="finish">
          <h3>
            Finished <Status status={view.end.stop_reason} />
          </h3>
          {view.end.error && <ErrorNote message={view.end.error} />}
          {view.end.final_text && view.end.final_text !== lastReply && (
            <Expandable text={view.end.final_text} lines={12} mono={false} />
          )}
        </div>
      ) : (
        <p className="muted">
          {summary.status === "running"
            ? "Still running… (updates automatically)"
            : "No end event: the run was interrupted."}
        </p>
      )}
    </section>
  );
}
