export function money(value: number | null | undefined): string {
  return value === null || value === undefined ? "–" : `$${value.toFixed(4)}`;
}

export function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "–";
  if (seconds < 1) return `${Math.round(seconds * 1000)} ms`;
  if (seconds < 60) return `${seconds.toFixed(1)} s`;
  return `${(seconds / 60).toFixed(1)} min`;
}

export function tokens(n: number): string {
  if (n < 1_000) return String(n);
  if (n < 1_000_000) return `${(n / 1_000).toFixed(n < 10_000 ? 1 : 0)}k`;
  return `${(n / 1_000_000).toFixed(1)}M`;
}

export function relativeTime(iso: string, now: Date = new Date()): string {
  const seconds = Math.round((now.getTime() - new Date(iso).getTime()) / 1000);
  if (seconds < 45) return "just now";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return `${Math.round(hours / 24)} d ago`;
}

export function shortId(id: string): string {
  return id.slice(-6);
}

export type Tone = "ok" | "bad" | "warn" | "busy" | "neutral";

export function statusTone(status: string | null | undefined): Tone {
  switch (status) {
    case "completed":
      return "ok";
    case "error":
    case "crashed":
    case "refusal":
      return "bad";
    case "running":
      return "busy";
    case "max_steps":
    case "max_cost":
    case "max_time":
    case "max_tokens":
    case "token_budget":
      return "warn";
    default:
      return "neutral";
  }
}

export interface DiffLine {
  kind: "add" | "del" | "hunk" | "meta" | "ctx";
  text: string;
}

const META_PREFIXES = ["+++", "---", "diff ", "index "];

export function parseDiff(patch: string): DiffLine[] {
  return patch.split("\n").map((text): DiffLine => {
    if (META_PREFIXES.some((prefix) => text.startsWith(prefix))) return { kind: "meta", text };
    if (text.startsWith("@@")) return { kind: "hunk", text };
    if (text.startsWith("+")) return { kind: "add", text };
    if (text.startsWith("-")) return { kind: "del", text };
    return { kind: "ctx", text };
  });
}

export interface Route {
  path: string[];
  params: URLSearchParams;
}

export function parseHash(hash: string): Route {
  let clean = hash.startsWith("#") ? hash.slice(1) : hash;
  if (clean.startsWith("/")) clean = clean.slice(1);
  const [pathPart = "", query = ""] = clean.split("?");
  return {
    path: pathPart.split("/").filter(Boolean).map(decodeURIComponent),
    params: new URLSearchParams(query),
  };
}
