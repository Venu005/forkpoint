// Types mirror the JSON from forkpoint/ui/api.py.

export interface RunSummary {
  id: string;
  created_at: string;
  finished_at: string | null;
  task: string;
  model: string;
  status: string;
  steps: number;
  total_tokens: number;
  cost_usd: number | null;
  duration_s: number | null;
  error: string | null;
  repo: string | null;
  sandbox: string | null;
  workspace: string | null;
  parent_run_id: string | null;
  fork_step: number | null;
}

export interface Usage {
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
}

export interface Decision {
  action: "allow" | "ask" | "deny";
  reason: string;
  outcome: string;
  approval: string | null;
}

export interface ToolCallView {
  id: string;
  name: string;
  arguments: Record<string, unknown>;
  decision: Decision | null;
  result: { content: string; is_error: boolean; duration_ms: number | null } | null;
}

export interface StepView {
  step: number;
  request: { message_count: number; request_hash: string; snapshot: string | null; reset: boolean } | null;
  response: {
    text: string;
    finish_reason: string;
    model: string;
    usage: Usage;
    duration_ms: number | null;
  } | null;
  error: string | null;
  tool_calls: ToolCallView[];
  compaction: {
    before_tokens: number;
    after_tokens: number;
    removed_messages: number;
    kept_messages: number;
    summary: string;
  } | null;
}

export interface RunView {
  task: string;
  config: Record<string, unknown>;
  sandbox: string | null;
  workspace: string | null;
  snapshots: boolean;
  parent_run_id: string | null;
  fork_step: number | null;
  steps: StepView[];
  end: {
    stop_reason: string;
    final_text?: string;
    error?: string | null;
    cost_usd?: number | null;
  } | null;
}

export interface RunDetail {
  summary: RunSummary;
  view: RunView;
  children: RunSummary[];
}

export interface ReplayReport {
  run_id: string;
  identical: boolean;
  steps_replayed: number;
  summary: string;
  mismatch: string | null;
  warnings: string[];
}

export interface DiffRow {
  step: number;
  same: boolean;
  a_text: string | null;
  b_text: string | null;
}

export interface Outcome {
  stop: string | null;
  steps: number;
  tokens: number;
  cost_usd: number | null;
  duration_s: number | null;
}

export interface RunDiff {
  a_id: string;
  b_id: string;
  steps: DiffRow[];
  a: Outcome;
  b: Outcome;
  related: string | null;
  first_divergence: number | null;
}

export interface EvalListItem {
  name: string;
  suite: string;
  created_at: string;
  models: string[];
  trials: number;
  tasks: number;
  pass_rates: Record<string, number>;
}

export interface TrialResult {
  task_id: string;
  difficulty: string;
  model: string;
  trial: number;
  passed: boolean;
  run_id: string | null;
  stop_reason: string;
  steps: number;
  cost_usd: number | null;
  duration_s: number;
  checks: { kind: string; passed: boolean; detail: string }[];
  failure: string | null;
  error: string | null;
}

export interface ModelSummary {
  model: string;
  trials: number;
  passed: number;
  pass_rate: number;
  pass_all_k: number;
  pass_any_k: number;
  mean_cost: number | null;
  mean_steps: number;
  p50_s: number;
  p95_s: number;
  failures: Record<string, number>;
}

export interface EvalReport {
  suite: string;
  created_at: string;
  models: string[];
  trials: number;
  tasks: { id: string; difficulty: string; tags: string[] }[];
  results: TrialResult[];
  summaries: ModelSummary[];
}

export class ApiError extends Error {}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = (await response.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // Not JSON: keep the status text.
    }
    throw new ApiError(detail);
  }
  return (await response.json()) as T;
}

const q = encodeURIComponent;

export const api = {
  runs: (status?: string, model?: string) => {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    if (model) params.set("model", model);
    return request<RunSummary[]>(`/api/runs?${params.toString()}`);
  },
  run: (id: string) => request<RunDetail>(`/api/runs/${q(id)}`),
  files: (id: string, step: number) =>
    request<{ diff: string | null; reason: string | null }>(`/api/runs/${q(id)}/steps/${step}/files`),
  replay: (id: string) => request<ReplayReport>(`/api/runs/${q(id)}/replay`, { method: "POST" }),
  diff: (a: string, b: string) => request<RunDiff>(`/api/diff?a=${q(a)}&b=${q(b)}`),
  evals: () => request<EvalListItem[]>("/api/evals"),
  evalReport: (name: string) => request<EvalReport>(`/api/evals/${q(name)}`),
};
