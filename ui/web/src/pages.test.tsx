import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import type { RunDetail, RunSummary } from "./api";
import { DiffPage } from "./pages/DiffPage";
import { RunPage } from "./pages/RunPage";
import { RunsPage } from "./pages/RunsPage";

const summary: RunSummary = {
  id: "20261130-120000-abc123",
  created_at: new Date().toISOString(),
  finished_at: null,
  task: "Fix the failing tests",
  model: "claude-opus-5-5",
  status: "completed",
  steps: 2,
  total_tokens: 1500,
  cost_usd: 0.012,
  duration_s: 4.2,
  error: null,
  repo: null,
  sandbox: "workdir",
  workspace: "/tmp/ws",
  parent_run_id: null,
  fork_step: null,
};

const detail: RunDetail = {
  summary,
  children: [{ ...summary, id: "20261130-130000-fff999", parent_run_id: summary.id, fork_step: 2 }],
  view: {
    task: "Fix the failing tests",
    config: {},
    sandbox: "workdir",
    workspace: "/tmp/ws",
    snapshots: true,
    parent_run_id: null,
    fork_step: null,
    end: { stop_reason: "completed", final_text: "Fixed the off-by-one." },
    steps: [
      {
        step: 1,
        request: { message_count: 1, request_hash: "abc", snapshot: "s1", reset: false },
        response: {
          text: "Let me look.",
          finish_reason: "tool_use",
          model: "claude-opus-5-5",
          usage: { input_tokens: 1000, output_tokens: 50, cache_read_tokens: 0, cache_write_tokens: 0 },
          duration_ms: 900,
        },
        error: null,
        compaction: null,
        tool_calls: [
          {
            id: "c1",
            name: "run_shell",
            arguments: { command: "git push" },
            decision: {
              action: "deny",
              reason: "command matches denied rule 'git push'",
              outcome: "denied",
              approval: null,
            },
            result: { content: "Blocked by policy", is_error: true, duration_ms: 1 },
          },
        ],
      },
    ],
  },
};

function mockFetch(routes: Record<string, unknown>) {
  const calls: string[] = [];
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push(`${init?.method ?? "GET"} ${url}`);
    const key = Object.keys(routes).find((prefix) => url.startsWith(prefix));
    if (!key) return new Response(JSON.stringify({ detail: `no route ${url}` }), { status: 404 });
    return new Response(JSON.stringify(routes[key]), { status: 200 });
  }) as typeof fetch;
  return calls;
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("RunsPage", () => {
  it("lists runs and enables compare once two are selected", async () => {
    mockFetch({ "/api/runs": [summary, { ...summary, id: "20261130-110000-def456", status: "error" }] });
    render(<RunsPage />);
    expect(await screen.findByText("abc123")).toBeTruthy();
    expect(within(screen.getByRole("table")).getByText("error")).toBeTruthy();
    const compare = screen.getByText(/Compare selected/);
    expect(compare.getAttribute("href")).toBeNull();
    fireEvent.click(screen.getByLabelText(`select ${summary.id}`));
    fireEvent.click(screen.getByLabelText("select 20261130-110000-def456"));
    expect(compare.getAttribute("href")).toContain("#/diff?a=");
  });

  it("shows an empty state", async () => {
    mockFetch({ "/api/runs": [] });
    render(<RunsPage />);
    expect(await screen.findByText("No runs yet.")).toBeTruthy();
  });
});

describe("RunPage", () => {
  it("renders steps, policy decisions, lineage and replays", async () => {
    const calls = mockFetch({
      [`/api/runs/${summary.id}/replay`]: {
        run_id: summary.id,
        identical: true,
        steps_replayed: 2,
        summary: "identical: 2 steps, 0 model calls",
        mismatch: null,
        warnings: [],
      },
      [`/api/runs/${summary.id}/steps/1/files`]: { diff: "--- a/x\n+++ b/x\n-old\n+new", reason: null },
      [`/api/runs/${summary.id}`]: detail,
    });
    render(<RunPage id={summary.id} />);
    expect(await screen.findByText("Fix the failing tests")).toBeTruthy();
    expect(screen.getByText("deny → denied")).toBeTruthy();
    expect(screen.getByText("Blocked by policy")).toBeTruthy();
    expect(screen.getByText("Fixed the off-by-one.")).toBeTruthy();
    expect(screen.getByText("fff999")).toBeTruthy(); // fork listed

    fireEvent.click(screen.getByText("Files"));
    expect(await screen.findByText("+new")).toBeTruthy();

    fireEvent.click(screen.getByText("Replay (0 model calls)"));
    expect(await screen.findByText("✓ Identical")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toBe("✓ Identical — 2 steps, 0 model calls");
    expect(calls).toContain(`POST /api/runs/${summary.id}/replay`);
  });

  it("shows API errors", async () => {
    mockFetch({});
    render(<RunPage id="nope" />);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("no route");
  });

  it("polls while the run is still going", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const running = {
      ...detail,
      summary: { ...summary, status: "running" },
      view: { ...detail.view, end: null },
    };
    const calls = mockFetch({ [`/api/runs/${summary.id}`]: running });
    render(<RunPage id={summary.id} />);
    expect(await screen.findByText(/Still running/)).toBeTruthy();
    await vi.advanceTimersByTimeAsync(2100);
    await waitFor(() => expect(calls.filter((c) => c.endsWith(summary.id)).length).toBeGreaterThan(1));
    vi.useRealTimers();
  });
});

describe("DiffPage", () => {
  it("highlights the first difference", async () => {
    mockFetch({
      "/api/diff": {
        a_id: summary.id,
        b_id: "20261130-130000-fff999",
        related: "b is a fork of the other at step 2",
        first_divergence: 2,
        steps: [
          { step: 1, same: true, a_text: "read_file({})", b_text: "read_file({})" },
          { step: 2, same: false, a_text: "reply: A", b_text: "reply: B" },
        ],
        a: { stop: "completed", steps: 2, tokens: 100, cost_usd: 0.01, duration_s: 1 },
        b: { stop: "completed", steps: 2, tokens: 150, cost_usd: 0.02, duration_s: 2 },
      },
    });
    render(<DiffPage a={summary.id} b="20261130-130000-fff999" />);
    expect(await screen.findByText("The runs first differ at step 2.")).toBeTruthy();
    expect(screen.getByText("reply: B")).toBeTruthy();
    expect(screen.getByText(/first difference/)).toBeTruthy();
    expect(screen.getByText("+50")).toBeTruthy();
  });
});
