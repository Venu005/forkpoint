import { api, type Outcome } from "../api";
import { ErrorNote, Loading, RunLink, Status } from "../components/ui";
import { duration, money, shortId, tokens } from "../format";
import { useLoad } from "../hooks";

function delta(a: number, b: number, format: (n: number) => string = String): string {
  const d = b - a;
  return d === 0 ? "" : `${d > 0 ? "+" : "−"}${format(Math.abs(d))}`;
}

function OutcomeTable({ a, b }: { a: Outcome; b: Outcome }) {
  return (
    <div className="table-wrap">
      <table className="table outcome">
        <thead>
          <tr>
            <th />
            <th>A</th>
            <th>B</th>
            <th>Δ</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>Result</td>
            <td>{a.stop && <Status status={a.stop} />}</td>
            <td>{b.stop && <Status status={b.stop} />}</td>
            <td />
          </tr>
          <tr>
            <td>Steps</td>
            <td className="num">{a.steps}</td>
            <td className="num">{b.steps}</td>
            <td className="num">{delta(a.steps, b.steps)}</td>
          </tr>
          <tr>
            <td>Tokens</td>
            <td className="num">{tokens(a.tokens)}</td>
            <td className="num">{tokens(b.tokens)}</td>
            <td className="num">{delta(a.tokens, b.tokens, tokens)}</td>
          </tr>
          <tr>
            <td>Cost</td>
            <td className="num">{money(a.cost_usd)}</td>
            <td className="num">{money(b.cost_usd)}</td>
            <td className="num">
              {a.cost_usd !== null && b.cost_usd !== null
                ? delta(a.cost_usd, b.cost_usd, (n) => `$${n.toFixed(4)}`)
                : ""}
            </td>
          </tr>
          <tr>
            <td>Time</td>
            <td className="num">{duration(a.duration_s)}</td>
            <td className="num">{duration(b.duration_s)}</td>
            <td />
          </tr>
        </tbody>
      </table>
    </div>
  );
}

export function DiffPage({ a, b }: { a: string; b: string }) {
  const diff = useLoad(() => api.diff(a, b), `${a}|${b}`);
  if (!a || !b) return <ErrorNote message="Pick two runs to compare on the Runs page." />;
  if (diff.error) return <ErrorNote message={diff.error} />;
  if (!diff.data) return <Loading />;
  const d = diff.data;
  return (
    <section>
      <div className="page-head">
        <h1>
          Compare <RunLink id={d.a_id}>{shortId(d.a_id)}</RunLink> and{" "}
          <RunLink id={d.b_id}>{shortId(d.b_id)}</RunLink>
        </h1>
      </div>
      {d.related && <p className="muted">{d.related}</p>}
      <div className={`note ${d.first_divergence === null ? "note-ok" : "note-warn"}`}>
        {d.first_divergence === null
          ? "The runs made the same choices at every step."
          : `The runs first differ at step ${d.first_divergence}.`}
      </div>
      <div className="table-wrap">
        <table className="table diff-table">
          <thead>
            <tr>
              <th className="num">Step</th>
              <th>A</th>
              <th>B</th>
            </tr>
          </thead>
          <tbody>
            {d.steps.map((row) => (
              <tr key={row.step} className={row.same ? "row-same" : "row-different"}>
                <td className="num">{row.step}</td>
                <td className="mono small">{row.a_text ?? "—"}</td>
                <td className="mono small">
                  {row.same ? <span className="muted">same</span> : (row.b_text ?? "—")}
                  {row.step === d.first_divergence && <span className="first-diff"> ◀ first difference</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <OutcomeTable a={d.a} b={d.b} />
    </section>
  );
}
