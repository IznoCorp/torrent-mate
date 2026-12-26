// The failed runs « Système » counts are listed, each a door to its own page.
//
// WHAT MAKES THIS NON-VACUOUS. The panel is produced over a history that also holds a success and a failure older than
// the window Système counts over: neither may be listed, and what the count holds beyond the list is said.
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined });
});
const opened = vi.hoisted(() => [] as string[][]);
const verbs = vi.hoisted(() => new Map<string, (value: string) => void>());
vi.mock("../../lib/verbs", () => ({ registerVerb: (name: string, run: never) => void verbs.set(name, run) }));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  panel: { produce: (...asked: string[]) => void opened.push(asked) },
}));

const { failedRunsPanel } = await import("./panel-failed-runs");
await i18next.changeLanguage("fr");

const DAY_MS = 24 * 3600 * 1000;
const run = (runUid: string, outcome: string, daysAgo: number) => ({
  runUid, outcome, startedAt: new Date(Date.now() - daysAgo * DAY_MS).toISOString(), endedAt: null, trigger: "web",
  dryRun: false, durationS: 1, kind: "maintenance", command: "library-gc", steps: [], error: null, title: null,
});
const produced = (counted: string) => failedRunsPanel(counted, { held: () => ({
  degraded: false, runs: [run("late", "error", 1), run("fine", "success", 1), run("early", "error", 6), run("old", "error", 9)],
}) } as never)!;
type Block = { type: string; text?: string; actions?: { target: object }[] } | null;

describe("the failed runs' panel", () => {
  it("lists the failures of the window, each leading to its own page", () => {
    const blocks = produced("2").blocs as Block[];
    expect(blocks.find((block) => block?.type === "actions")!.actions!.map((one) => one.target))
      .toEqual([{ run: "late" }, { run: "early" }]);
    expect(blocks.some((block) => block?.type === "note")).toBe(false);
  });

  it("says how many it does not find among those counted", () => {
    const note = (produced("5").blocs as Block[]).find((block) => block?.type === "note")!;
    expect(note.text).toBe(i18next.t("panels.failedRuns.more", { count: 3 }));
  });

  it("is what the row's verb opens", () => {
    verbs.get("failed-runs")!("7");
    expect(opened).toEqual([["failed-runs", "7"]]);
  });
});
