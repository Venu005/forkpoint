import { useState, type ReactNode } from "react";

import { parseDiff, statusTone, type Tone } from "../format";

export function Badge({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

export function Status({ status }: { status: string }) {
  return <Badge tone={statusTone(status)}>{status.replace(/_/g, " ")}</Badge>;
}

export function Loading() {
  return <p className="muted">Loading…</p>;
}

export function ErrorNote({ message }: { message: string }) {
  return (
    <div className="note note-bad" role="alert">
      {message}
    </div>
  );
}

/** Long text collapsed to a few lines until expanded. */
export function Expandable({
  text,
  lines = 8,
  tone,
  mono = true,
}: {
  text: string;
  lines?: number;
  tone?: "bad";
  mono?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const count = text.split("\n").length;
  const long = count > lines || text.length > lines * 120;
  const className = `${mono ? "pre" : "prose"} ${tone === "bad" ? "pre-bad" : ""}`;
  return (
    <div className="expandable">
      <div
        className={className}
        style={!open && long ? { maxHeight: `${lines * 1.45}em`, overflow: "hidden" } : undefined}
      >
        {text}
      </div>
      {long && (
        <button type="button" className="link-button" onClick={() => setOpen(!open)}>
          {open ? "Show less" : `Show all (${count} lines)`}
        </button>
      )}
    </div>
  );
}

export function DiffView({ patch }: { patch: string }) {
  if (!patch.trim()) return <p className="muted">No file changes in this step.</p>;
  return (
    <div className="diff" aria-label="file changes">
      {parseDiff(patch).map((line, index) => (
        <div key={index} className={`diff-line diff-${line.kind}`}>
          {line.text || " "}
        </div>
      ))}
    </div>
  );
}

export function Stat({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="stat">
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
    </div>
  );
}

export function RunLink({ id, children }: { id: string; children?: ReactNode }) {
  return (
    <a className="mono" href={`#/runs/${encodeURIComponent(id)}`}>
      {children ?? id}
    </a>
  );
}
