// « Chercher maintenant » says queued, held, refused and failed in its own words, and lets nothing escape.
//
// WHAT MAKES THIS NON-VACUOUS. The verb is RUN as the tap runs it (`sheetprim` with a status that is
// not « to_grab »), as a detached promise: a refusal that escaped `searchNow` would be an unhandled
// rejection, a held search worded as queued would announce a search nothing sent.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import { forgetGestures } from "../../lib/one-gesture";

const said: string[] = [];
const stale: unknown[] = [];
const sent: string[] = [];
const verbs = new Map<string, (value: string, element?: unknown) => void>();
const HELD_ANSWER = Symbol.for("test-held");
let refusal: unknown = null;
let answer: unknown;
/** What the settled run counted; none where it searched nothing. */
let counts: Record<string, number> | null = null;
let grabbed: number | null = null;
/** Whether its run has settled. */
let settled = true;

vi.mock("../../lib/query-client", () => ({
  onReplayed: () => undefined,
  HELD: Symbol.for("test-held"),
  send: async (method: string, path: string) => {
    sent.push(`${method} ${path}`);
    if (refusal !== null) throw refusal;
    return answer;
  },
  // A HOUSEHOLD MEMBER'S ACCOUNT: the runs are refused to it, so what its search came to is read with its status.
  read: async (path: string) => {
    if (path.startsWith("/api/v1/pipeline/history/")) throw { status: 403, code: "right.missing" };
    const searchCounts = !settled || counts === null ? null : {
      waitingTried: 0, waitingRemoved: 0, unverifiedNoSeeders: 0, unverifiedKeyRefused: 0, unverifiedNotAsked: 0,
      unverifiedSilent: 0, unverifiedPartly: 0, unverifiedFailed: 0, ...counts, grabbed: grabbed ?? 0,
    };
    return { cadence: "20 3,15 * * *", nextSearch: null, runState: settled ? "settled" : "running", searchCounts };
  },
  isRequestFailure: (failure: unknown) => typeof failure === "object" && failure !== null && "status" in failure,
  sharedQueryClient: {
    invalidateQueries: async ({ queryKey }: { queryKey: unknown }) => void stale.push(queryKey),
  },
}));
// THE KEY CROSSING is the module `lib/follow-key.test.ts` proves; here it answers a key, so the verb's own words are what is read.
vi.mock("../../lib/follow-key", () => ({
  followKeyOfTitle: async () => "tvdb:1",
  followSegment: encodeURIComponent,
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => said.push(message) },
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
  fillLandingDoor: () => undefined,
  followLink: undefined,
  replaceAddress: undefined,
  redraw: () => undefined,
  bridge: {},
  icons: {},
  dialog: undefined,
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string) => void) => void verbs.set(name, run),
}));

const { askedOutcomes, forgetAskedOutcomes } = await import("../../lib/asked-outcomes");
await import("./verbs");
const { resumeAskedOutcomes } = await import("./plex-check-watch");

/** Runs the primary act of a follow that is not waiting to be taken, and lets its promise settle. */
async function search(): Promise<void> {
  // THE ACT CARRIES THE FOLLOW'S KEY beside the title (served-state P1): it is what the search is addressed by.
  verbs.get("sheetprim")?.("Lucky|followed", { dataset: { followKey: "tvdb:1" } });
  await vi.advanceTimersByTimeAsync(20);
}

describe("« chercher maintenant »", () => {
  afterEach(() => {
    vi.clearAllTimers();
    vi.useRealTimers();
  });

  beforeEach(() => {
    vi.useFakeTimers();
    forgetAskedOutcomes();
    settled = true;
    said.length = 0;
    stale.length = 0;
    sent.length = 0;
    refusal = null;
    answer = undefined;
    counts = null;
    grabbed = null;
  });

  it("says the search is queued, « en file », for that title", async () => {
    answer = { queued: true, runUid: "run-1" };
    await search();
    expect(said).toEqual([i18next.t("verbs.acquisition.searchQueued", { title: "Lucky" })]);
  });

  it.each([
    [{ available: 3, waiting: 14, unverified: 0, abandoned: 1 }, ["searchDone", { count: 17, found: 3 }]],
    [{ available: 0, waiting: 0, unverified: 2, unverifiedSilent: 2 }, ["searchSilent", { count: 2 }]],
    [{ available: 0, waiting: 0, unverified: 1, unverifiedNoSeeders: 1 }, ["searchNoSeeders", { count: 1 }]],
    [{ available: 0, waiting: 0, unverified: 1, unverifiedKeyRefused: 1 }, ["searchKeyRefused", { count: 1 }]],
    [{ available: 0, waiting: 0, unverified: 3, unverifiedNotAsked: 3 }, ["searchNotAsked", { count: 3 }]],
    [{ available: 0, waiting: 0, unverified: 1, unverifiedPartly: 1 }, ["searchPartly", { count: 1 }]],
    [{ available: 0, waiting: 0, unverified: 1, unverifiedFailed: 1 }, ["searchFailed", { count: 1 }]],
    // A run recorded before the causes were counted.
    [{ available: 0, waiting: 0, unverified: 2 }, ["searchFailed", { count: 2 }]],
    [{ available: 0, waiting: 0, unverified: 0, abandoned: 1 }, ["searchNone", {}]],
  ] as const)("says, once its run has settled, what was really searched: %o", async (counted, [key, facts]) => {
    answer = { queued: true, runUid: "run-1" };
    counts = counted;
    await search();
    await vi.advanceTimersByTimeAsync(2_000);
    const taken = counted.available > 0 ? ` ${i18next.t("verbs.acquisition.searchNotTaken")}` : "";
    expect(said.at(-1)).toBe(i18next.t(`verbs.acquisition.${key}`, { title: "Lucky", ...facts }) + taken);
    expect(said).toHaveLength(2);
  });

  // IT TAKES WHAT IT FOUND in the same run (the operator, 2026-12-31): « à récupérer » was said of what downloads.
  it.each([[2, "searchTaken"], [0, "searchNotTaken"], [null, "searchNotTaken"]] as const)(
    "says whether what it found is downloading: %o taken", async (count, key) => {
      answer = { queued: true, runUid: "run-1" };
      counts = { available: 2, waiting: 0, unverified: 0 };
      grabbed = count;
      await search();
      await vi.advanceTimersByTimeAsync(2_000);
      expect(said.at(-1)).toBe(`${i18next.t("verbs.acquisition.searchDone", { title: "Lucky", count: 2, found: 2 })} ${i18next.t(`verbs.acquisition.${key}`, { count: count ?? 0 })}`);
    });

  it("says each cause in its own sentence, never one for another", async () => {
    answer = { queued: true, runUid: "run-1" };
    counts = { available: 0, waiting: 2, unverified: 2, unverifiedNoSeeders: 1, unverifiedKeyRefused: 1 };
    await search();
    await vi.advanceTimersByTimeAsync(2_000);
    expect(said.at(-1)).toBe([["searchDone", { count: 2, found: 0 }], ["searchNoSeeders", { count: 1 }], ["searchKeyRefused", { count: 1 }]]
      .map(([key, facts]) => i18next.t(`verbs.acquisition.${key as string}`, { title: "Lucky", ...(facts as object) })).join(" "));
    expect(said.at(-1)).not.toMatch(/pas répondu/); // french-ok: the words of the catalogue
  });

  it("says of a search that found only releases already tried that they are not taken again", async () => {
    answer = { queued: true, runUid: "run-1" };
    counts = { available: 0, waiting: 1, waitingTried: 1, unverified: 0 };
    await search();
    await vi.advanceTimersByTimeAsync(2_000);
    expect(said.at(-1)).toContain(i18next.t("verbs.acquisition.searchOnlyTried", { title: "Lucky", count: 1 }));
  });

  it("says of a search that found only a release whose download was removed that it was", async () => {
    answer = { queued: true, runUid: "run-1" };
    counts = { available: 0, waiting: 1, waitingRemoved: 1, unverified: 0 };
    await search();
    await vi.advanceTimersByTimeAsync(2_000);
    expect(said.at(-1)).toContain(i18next.t("verbs.acquisition.searchOnlyRemoved", { title: "Lucky", count: 1 }));
  });

  // THE PAGE LOADED AGAIN meanwhile, its result came with nobody told.
  it("says, once, what a search asked for before the page was loaded came to", async () => {
    answer = { queued: true, runUid: "run-1" };
    counts = { available: 1, waiting: 0, unverified: 0 };
    settled = false;
    await search();
    vi.clearAllTimers();
    expect(askedOutcomes()).toMatchObject({ "run-1": { kind: "search", title: "Lucky" } });
    said.length = 0;
    settled = true;
    resumeAskedOutcomes({} as never);
    await vi.advanceTimersByTimeAsync(2_000);
    expect(said).toEqual([`${i18next.t("verbs.acquisition.searchDone", { title: "Lucky", count: 1, found: 1 })} ${i18next.t("verbs.acquisition.searchNotTaken")}`]);
    resumeAskedOutcomes({} as never);
    await vi.advanceTimersByTimeAsync(2_000);
    expect(said).toHaveLength(1);
  });

  it("asks one search for two taps, even just after the answer, and another a moment later", async () => {
    answer = { queued: true, runUid: "run-1" };
    verbs.get("sheetprim")?.("Lucky|followed", { dataset: { followKey: "tvdb:1" } });
    await search();
    expect(sent).toHaveLength(1);
    await search();
    expect(sent).toHaveLength(1);
    // A MOMENT LATER: a tap just after the answer belongs to the gesture before it.
    forgetGestures();
    await search();
    expect(sent).toHaveLength(2);
  });

  it("leaves the result to be read later, from the follow and its releases", async () => {
    answer = { queued: true, runUid: "run-1" };
    await search();
    // Nothing is stale at the answer: the search has not run yet.
    expect(stale).toEqual([]);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(stale).toEqual([["/api/v1/acquisition/followed"], ["/api/v1/acquisition/releases"]]);
  });

  it("says a held search is held, not found", async () => {
    answer = HELD_ANSWER;
    await search();
    expect(said).toEqual([i18next.t("verbs.acquisition.held")]);
  });

  it("says a refused search is refused and lets nothing escape", async () => {
    refusal = { status: 403, title: "no", code: "auth.forbidden" };
    await search();
    expect(said).toEqual([i18next.t("verbs.acquisition.refused")]);
  });

  // A SEARCH NO PASS WOULD ACT ON IS REFUSED BY ITS OWN CODE (journeys of 2026-12-25): the server queued it for a
  // paused follow, or one holding no open ask, and the idle pass told nobody.
  it.each([
    // french-ok: the rendered words
    ["follow.paused", "Ce suivi est en pause : aucune recherche n'a été lancée. Réactivez-le pour le chercher."],
    // french-ok: the rendered words
    ["acquisition.nothing_sought", "Rien n'attend une recherche pour ce titre : aucune recherche n'a été lancée."],
  ])("says why the server refused the search: %s", async (code, words) => {
    refusal = { status: 409, title: "no", code };
    await search();
    expect(said).toEqual([words]);
  });

  it("words a network error as failed, not refused", async () => {
    refusal = new TypeError("network down");
    await search();
    expect(said).toEqual([i18next.t("verbs.acquisition.failed")]);
  });
});

describe("« Compléter → Acquisitions » (row 836, L1)", () => {
  afterEach(() => {
    vi.clearAllTimers();
    vi.useRealTimers();
  });

  beforeEach(() => {
    vi.useFakeTimers();
    said.length = 0;
    sent.length = 0;
    refusal = null;
    answer = { queued: true, runUid: "run-2" };
  });

  it("searches a followed series as « Chercher maintenant » does, and says what the server answered", async () => {
    verbs.get("complete")?.("Lucky", { dataset: { followKey: "tvdb:1" } });
    await vi.advanceTimersByTimeAsync(20);
    expect(sent).toEqual(["POST /api/v1/acquisition/followed/tvdb%3A1/search"]);
    expect(said).toEqual([i18next.t("verbs.acquisition.searchQueued", { title: "Lucky" })]);
  });

  it("sends nothing for a followed series whose search is not the account's, and says so", async () => {
    verbs.get("complete")?.("Lucky", { dataset: { completeSearch: "not-offered" } });
    await vi.advanceTimersByTimeAsync(20);
    expect(sent).toEqual([]);
    expect(said).toEqual([i18next.t("verbs.acquisition.completionNotOffered", { title: "Lucky" })]);
  });
});
