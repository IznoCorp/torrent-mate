// The end of a maintenance command, of a season's recovery and of a cross-seed is said wherever its reader is, once,
// the page loaded again meanwhile or not.
//
// WHAT MAKES THIS NON-VACUOUS. The real acts keep what is owed; the page loaded again is the resuming the boot makes,
// over what the device kept. The server answers each read in turn: still going, then ended.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "./unit-words";

const world = vi.hoisted(() => ({ said: [] as string[], reads: [] as unknown[], answer: {} as unknown }));

vi.mock("./shell-doors", () => ({
  toast: { show: ({ message, standing }: { message: string; standing?: boolean }) => void (standing || world.said.push(message)) },
  panel: { redraw: () => undefined }, dialog: undefined, followedMedia: undefined,
}));
vi.mock("./query-client", async (importOriginal) => ({
  isRequestFailure: (await importOriginal<typeof import("./query-client")>()).isRequestFailure,
  HELD: Symbol("held"),
  sharedQueryClient: undefined,
  send: async () => world.answer,
  read: async () => {
    const next = world.reads.length > 1 ? world.reads.shift() : world.reads[0];
    if (typeof (next as { status?: unknown }).status === "number") throw next;
    return next;
  },
}));

const { askedOutcomes, forgetAskedOutcomes } = await import("./asked-outcomes");
const { sendRun } = await import("../features/maintenance/action-verbs");
const { resumeAskedCommands, watchCommand } = await import("../features/maintenance/command-end");
const { resumeAskedCrossSeeds, watchCrossSeed } = await import("../features/trackers/cross-seed-end");
const { grabSeason } = await import("../features/media/season-grab");
const { actionWords } = await import("../features/maintenance/compose");

const COMMAND = "library-status";
const TITLE = actionWords(COMMAND).title;
const HASH = "a".repeat(40);
const client = { setQueryData: () => undefined, refetchQueries: async () => undefined } as never;
const run = (outcome: string, more: object = {}) => ({ runUid: "run-1", outcome, steps: [], error: null, ...more });

/** The torrents, one origin with the pairs given. */
const torrents = (...pairs: object[]) => ({ downloads: [{
  infoHash: HASH, title: "Invented Film", crossSeed: { titleExcluded: false, pairs: pairs.map((pair) => ({
    tracker: "alpha", state: "noMatch", reason: null, uploadIssue: null, publication: null, searching: false, uploading: false, ...pair,
  })) },
}] });

beforeEach(async () => {
  vi.useFakeTimers();
  forgetAskedOutcomes();
  Object.assign(world, { said: [], reads: [], answer: {} });
  await i18next.changeLanguage("fr");
});

describe("a maintenance command", () => {
  it.each([
    ["success", false, "ended"], ["success", true, "endedDry"], ["killed", false, "stopped"], ["error", false, "failed"],
  ] as const)("ended « %s » (blank: %s) is said so, once", async (outcome, dry, sentence) => {
    world.answer = { uid: "run-1" };
    world.reads = [run("queued"), run("running"), run(outcome)];
    await sendRun(client, COMMAND, dry);
    await vi.advanceTimersByTimeAsync(30_000);
    resumeAskedCommands();
    await vi.advanceTimersByTimeAsync(30_000);
    expect(world.said.slice(1)).toEqual([i18next.t(`verbs.maintenance.${sentence}`, { title: TITLE })]);
  });

  it("is said by the page loaded after it", async () => {
    world.reads = [run("running")];
    watchCommand("run-1", COMMAND, false);
    vi.clearAllTimers();
    world.reads = [run("success")];
    resumeAskedCommands();
    await vi.advanceTimersByTimeAsync(30_000);
    expect(world.said).toEqual([i18next.t("verbs.maintenance.ended", { title: TITLE })]);
  });

  it("is followed to its end when it lasts an hour", async () => {
    world.reads = [run("running")];
    watchCommand("run-1", COMMAND, false);
    await vi.advanceTimersByTimeAsync(3_600_000);
    expect(world.said).toEqual([]);
    world.reads = [run("success")];
    await vi.advanceTimersByTimeAsync(61_000);
    expect(world.said).toHaveLength(1);
  });
});

describe("a season's recovery", () => {
  it("says what its search came to", async () => {
    world.answer = { season: 2, absorbedCount: 3, queued: true, reused: false, runUid: "run-2" };
    world.reads = [{ runState: "settled", searchCounts: {
      available: 1, waiting: 1, waitingTried: 0, waitingRemoved: 0, unverified: 0, unverifiedNoSeeders: 0,
      unverifiedKeyRefused: 0, unverifiedNotAsked: 0, unverifiedSilent: 0, unverifiedPartly: 0, unverifiedFailed: 0, grabbed: 1 } }];
    await grabSeason("Invented Show", 2, "tvdb:1");
    expect(askedOutcomes()).toMatchObject({ "run-2": { kind: "search", title: "Invented Show" } });
    await vi.advanceTimersByTimeAsync(30_000);
    expect(world.said.slice(1)).toEqual([`${i18next.t("verbs.acquisition.searchDone", { title: "Invented Show", count: 2, found: 1 })} ${i18next.t("verbs.acquisition.searchTaken", { count: 1 })}`]);
  });
});

describe("a cross-seed", () => {
  const words = (pairs: string) => i18next.t("verbs.crossSeed.end", { title: "Invented Film", pairs });
  const pair = (tracker: string, state: string) =>
    i18next.t("verbs.crossSeed.endPair", { tracker, state: i18next.t(`screens.crossSeed.states.${state}`) });

  it("says what each tracker asked about came to, once none waits any more, and the others not at all", async () => {
    world.reads = [
      torrents({ searching: true }, { tracker: "beta" }), torrents({ state: "active" }, { tracker: "beta" }, { tracker: "gamma" }),
    ];
    watchCrossSeed(HASH, ["alpha", "beta"]);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(world.said).toEqual([words(`${pair("alpha", "active")} ${pair("beta", "noMatch")}`)]);
  });

  it("says why one failed, on the page loaded after it", async () => {
    world.reads = [torrents({ uploading: true })];
    watchCrossSeed(HASH, ["alpha"]);
    vi.clearAllTimers();
    world.reads = [torrents({ state: "error", reason: "inject_failed" })];
    resumeAskedCrossSeeds();
    await vi.advanceTimersByTimeAsync(30_000);
    const reason = i18next.t("screens.crossSeed.reasons.inject_failed");
    expect(world.said).toEqual([words(i18next.t("verbs.crossSeed.endFailed", { tracker: "alpha", reason }))]);
  });

  it("is still owed where the client was silent once: its empty list is no torrent gone", async () => {
    world.reads = [
      torrents({ searching: true }), { clientAvailable: false, clientOff: false, downloads: [] }, torrents({ state: "active" }),
    ];
    watchCrossSeed(HASH, ["alpha"]);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(world.said).toEqual([words(pair("alpha", "active"))]);
  });

  it("is forgotten where the torrent left the client", async () => {
    world.reads = [{ downloads: [] }];
    watchCrossSeed(HASH, ["alpha"]);
    await vi.advanceTimersByTimeAsync(30_000);
    expect([world.said, askedOutcomes()]).toEqual([[], {}]);
  });
});
