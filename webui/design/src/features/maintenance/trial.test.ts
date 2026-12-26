// When « Lancer pour de vrai » is open, and what it says when it is not (O-3 = A).
//
// WHAT MAKES THIS NON-VACUOUS. Each reason is driven over the same successful trial, so the
// one fact that changes is the one that closes the button; and the same facts with nothing
// wrong open it.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { rightsOf } from "../../lib/rights";
import type { Schemas } from "../../lib/contract-schemas";
import { realRunOf, trialQuery, TRIAL_VALID_MS, type TrialRead } from "./trial";

const read = vi.hoisted(() => vi.fn());
vi.mock("../../lib/query-client", () => ({ read }));

const NOW = Date.parse("2026-12-08T14:00:00Z");
const ENDED = NOW - 60_000;

/** The rights of an account of one role on an instance forbidding some writes. */
function rights(carried: string[], forbiddenWrites: string[] = []) {
  return rightsOf({ id: "a", role: { id: "r", kind: "ordinary", rights: carried }, forbiddenWrites } as never);
}

const MAY = rights(["pipeline.control", "library.delete"]);
const TRIAL: TrialRead = { degraded: false, trial: { runUid: "trial", endedAt: ENDED, output: "would delete 2 folders" } };
const FACTS = { rights: MAY, unavailable: false, read: TRIAL, failed: false, now: NOW };

describe("« Lancer pour de vrai »", () => {
  it("is open on a trial that just succeeded, and closes 30 minutes after it ended", () => {
    expect(realRunOf(FACTS)).toEqual({ kind: "open", trial: TRIAL.trial, closesAt: ENDED + TRIAL_VALID_MS });
    expect(realRunOf({ ...FACTS, now: ENDED + TRIAL_VALID_MS - 1 }).kind).toBe("open");
    expect(realRunOf({ ...FACTS, now: ENDED + TRIAL_VALID_MS })).toEqual({ kind: "expired", trial: TRIAL.trial });
  });

  it.each([
    ["noTrial", { read: { degraded: false, trial: null } }],
    ["reading", { read: undefined }],
    ["unreadable", { read: undefined, failed: true }],
    ["unreadable", { read: { degraded: true, trial: null } }],
    ["right", { rights: rights(["pipeline.control"]) }],
    ["instance", { rights: rights(["pipeline.control", "library.delete"], ["library.delete"]) }],
    ["unavailable", { unavailable: true }],
  ])("%s: stays closed", (kind, change) => {
    expect(realRunOf({ ...FACTS, ...change }).kind).toBe(kind);
  });

  it("says the instance before the role: the preprod refuses every account", () => {
    expect(realRunOf({ ...FACTS, rights: rights([], ["library.delete"]) }).kind).toBe("instance");
  });
});

describe("the trial read", () => {
  const run = (over: Partial<Schemas["RunSummary"]>) => ({
    runUid: "u1", command: "library-clean", dryRun: true, outcome: "success",
    endedAt: "2026-12-08T13:59:00Z", ...over,
  });
  const answers = (runs: unknown[], detail: Record<string, unknown> = {}, degraded = false) => {
    read.mockImplementation(async (path: string) => path === "/api/v1/pipeline/history"
      ? { runs, total: runs.length, degraded }
      : { optionsJson: "{}", outputTail: "two folders", ...detail });
  };
  const asked = () => trialQuery("library-clean").queryFn();

  beforeEach(() => read.mockReset());

  it("is the newest successful dry run of the SAME command, with what it wrote", async () => {
    answers([run({ runUid: "old", endedAt: "2026-12-08T13:00:00Z" }), run({ runUid: "new" })]);
    expect(await asked()).toEqual({ degraded: false, trial: { runUid: "new", endedAt: ENDED, output: "two folders" } });
    expect(read).toHaveBeenLastCalledWith("/api/v1/pipeline/history/new");
  });

  it.each([
    ["another command", { command: "library-validate" }],
    ["a real run", { dryRun: false }],
    ["a failed trial", { outcome: "error" as const }],
    ["a trial still going", { outcome: "running" as const, endedAt: null }],
  ])("%s opens nothing", async (_what, over) => {
    answers([run(over)]);
    expect(await asked()).toEqual({ degraded: false, trial: null });
  });

  it("a trial narrowed by an option opens nothing, as the server reads it", async () => {
    answers([run({})], { optionsJson: "{\"disk\": \"one\"}" });
    expect(await asked()).toEqual({ degraded: false, trial: null });
  });

  it("a history that cannot be read says so", async () => {
    answers([], {}, true);
    expect(await asked()).toEqual({ degraded: true, trial: null });
  });
});
