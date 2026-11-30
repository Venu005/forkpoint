import { useHashRoute } from "./hooks";
import { DiffPage } from "./pages/DiffPage";
import { EvalPage, EvalsPage } from "./pages/EvalsPage";
import { RunPage } from "./pages/RunPage";
import { RunsPage } from "./pages/RunsPage";

function Page() {
  const { path, params } = useHashRoute();
  const [section, id] = path;
  if (section === "runs" && id) return <RunPage key={id} id={id} />;
  if (section === "diff") return <DiffPage a={params.get("a") ?? ""} b={params.get("b") ?? ""} />;
  if (section === "evals" && id) return <EvalPage key={id} name={id} />;
  if (section === "evals") return <EvalsPage />;
  return <RunsPage />;
}

export function App() {
  const { path } = useHashRoute();
  const section = path[0] ?? "runs";
  return (
    <>
      <header className="topbar">
        <a className="brand" href="#/">
          <span className="brand-mark" aria-hidden="true">
            ⟲
          </span>{" "}
          Forkpoint
        </a>
        <nav>
          <a className={section === "runs" || section === "diff" ? "active" : ""} href="#/">
            Runs
          </a>
          <a className={section === "evals" ? "active" : ""} href="#/evals">
            Evals
          </a>
        </nav>
      </header>
      <main className="container">
        <Page />
      </main>
    </>
  );
}
