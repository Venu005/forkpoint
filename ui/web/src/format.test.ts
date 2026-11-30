import { duration, money, parseDiff, parseHash, relativeTime, statusTone, tokens } from "./format";

describe("formatting", () => {
  it("formats money, durations and tokens", () => {
    expect(money(null)).toBe("–");
    expect(money(0.01234)).toBe("$0.0123");
    expect(duration(0.25)).toBe("250 ms");
    expect(duration(12.34)).toBe("12.3 s");
    expect(duration(150)).toBe("2.5 min");
    expect(tokens(950)).toBe("950");
    expect(tokens(1_500)).toBe("1.5k");
    expect(tokens(45_000)).toBe("45k");
    expect(tokens(2_300_000)).toBe("2.3M");
  });

  it("describes times relative to now", () => {
    const now = new Date("2026-11-30T12:00:00Z");
    expect(relativeTime("2026-11-30T11:59:50Z", now)).toBe("just now");
    expect(relativeTime("2026-11-30T11:30:00Z", now)).toBe("30 min ago");
    expect(relativeTime("2026-11-30T06:00:00Z", now)).toBe("6 h ago");
    expect(relativeTime("2026-11-27T12:00:00Z", now)).toBe("3 d ago");
  });

  it("maps statuses to tones", () => {
    expect(statusTone("completed")).toBe("ok");
    expect(statusTone("crashed")).toBe("bad");
    expect(statusTone("running")).toBe("busy");
    expect(statusTone("max_cost")).toBe("warn");
    expect(statusTone("something-new")).toBe("neutral");
  });
});

describe("parsing", () => {
  it("classifies unified diff lines", () => {
    const kinds = parseDiff("diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n+new\n same").map(
      (line) => line.kind,
    );
    expect(kinds).toEqual(["meta", "meta", "meta", "hunk", "del", "add", "ctx"]);
  });

  it("parses hash routes", () => {
    const route = parseHash("#/diff?a=run-1&b=run%202");
    expect(route.path).toEqual(["diff"]);
    expect(route.params.get("b")).toBe("run 2");
    expect(parseHash("#/runs/20261130-1").path).toEqual(["runs", "20261130-1"]);
    expect(parseHash("").path).toEqual([]);
  });
});
