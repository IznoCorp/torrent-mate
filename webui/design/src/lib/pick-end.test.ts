// A release picked and accepted, then not taken: who picked it is told why, once, the page loaded again or not.
//
// WHAT MAKES THIS NON-VACUOUS. The status answers each read in turn: the run still going, then settled with the reason
// its worker recorded. A pick that was taken says nothing more: its download shows in « En cours ».
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "./unit-words";

type Status = { runState: string | null; runError: string | null };
const world = vi.hoisted(() => ({ said: [] as string[], reads: [] as Status[], refreshed: [] as string[] }));

vi.mock("./shell-doors", () => ({ toast: { show: ({ message }: { message: string }) => void world.said.push(message) } }));
vi.mock("./query-client", async (original) => ({
  isRequestFailure: (await original<typeof import("./query-client")>()).isRequestFailure,
  sharedQueryClient: { invalidateQueries: ({ queryKey }: { queryKey: string[] }) => void world.refreshed.push(queryKey[0]) },
  read: async () => (world.reads.length > 1 ? world.reads.shift() : world.reads[0]),
}));

const { askedOutcomes, forgetAskedOutcomes } = await import("./asked-outcomes");
const { watchPick } = await import("./pick-end");
const { resumeAskedOutcomes } = await import("../features/acquisition/plex-check-watch");

const GOING = { runState: "running", runError: null };
const ended = (runError: string | null) => ({ runState: "settled", runError });
const sentence = (code: string) =>
  i18next.t("verbs.releases.notTaken", { title: "Invented Show", why: i18next.t(`screens.run.errors.${code}`) });

beforeEach(async () => {
  vi.useFakeTimers();
  forgetAskedOutcomes();
  Object.assign(world, { said: [], reads: [], refreshed: [] });
  await i18next.changeLanguage("fr");
});

describe("a release picked and accepted", () => {
  it.each([
    ["release_already_chosen", "release_already_chosen"],
    ["release_gone", "release_gone"],
    // An outage: its own words need facts the status does not carry.
    ["torrent_category_missing", "release_not_taken"],
  ])("not taken for « %s » says so once, and reads the queue again", async (runError, said) => {
    world.reads = [GOING, ended(runError)];
    watchPick("run-1", "Invented Show");
    await vi.advanceTimersByTimeAsync(30_000);
    expect(world.said).toEqual([sentence(said)]);
    expect(world.refreshed).toContain("/api/v1/acquisition/to-handle");
    expect(askedOutcomes()).toEqual({});
  });

  it("taken says nothing more", async () => {
    world.reads = [GOING, ended(null)];
    watchPick("run-1", "Invented Show");
    await vi.advanceTimersByTimeAsync(30_000);
    expect([world.said, askedOutcomes()]).toEqual([[], {}]);
  });

  it("is told by the page loaded after it", async () => {
    world.reads = [GOING];
    watchPick("run-1", "Invented Show");
    vi.clearAllTimers();
    world.reads = [ended("release_already_chosen")];
    resumeAskedOutcomes({} as never);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(world.said).toEqual([sentence("release_already_chosen")]);
  });
});
