// « Chercher maintenant » says queued, held, refused and failed in its own words, and lets nothing escape.
//
// WHAT MAKES THIS NON-VACUOUS. The verb is RUN as the tap runs it (`sheetprim` with a status that is
// not « to_grab »), as a detached promise: a refusal that escaped `searchNow` would be an unhandled
// rejection, a held search worded as queued would announce a search nothing sent.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const said: string[] = [];
const stale: unknown[] = [];
const sent: string[] = [];
const verbs = new Map<string, (value: string, element?: unknown) => void>();
const HELD_ANSWER = Symbol.for("test-held");
let refusal: unknown = null;
let answer: unknown;

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  send: async (method: string, path: string) => {
    sent.push(`${method} ${path}`);
    if (refusal !== null) throw refusal;
    return answer;
  },
  read: async () => ({ cadence: "20 3,15 * * *", nextSearch: null, runState: "settled" }),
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

await import("./verbs");

/** Runs the primary act of a follow that is not waiting to be taken, and lets its promise settle. */
async function search(): Promise<void> {
  // THE ACT CARRIES THE FOLLOW'S KEY beside the title (served-state P1): it is what the search is addressed by.
  verbs.get("sheetprim")?.("Lucky|followed", { dataset: { followKey: "tvdb:1" } });
  await vi.advanceTimersByTimeAsync(20);
}

describe("« chercher maintenant »", () => {
  afterEach(() => {
    vi.clearAllTimers();
    vi.useRealTimers();
  });

  beforeEach(() => {
    vi.useFakeTimers();
    said.length = 0;
    stale.length = 0;
    sent.length = 0;
    refusal = null;
    answer = undefined;
  });

  it("says the search is queued, « en file », for that title", async () => {
    answer = { queued: true, runUid: "run-1" };
    await search();
    expect(said).toEqual([i18next.t("verbs.acquisition.searchQueued", { title: "Lucky" })]);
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
    ["follow.paused", "Ce suivi est en pause : aucune recherche n'a été lancée. Réactivez-le pour le chercher."],
    // french-ok: the rendered words
    ["acquisition.nothing_sought", "Rien n'attend une recherche pour ce titre : aucune recherche n'a été lancée."],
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

describe("« Compléter → Acquisitions » (row 836, L1)", () => {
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

  it("searches a followed series as « Chercher maintenant » does, and says what the server answered", async () => {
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
    // TRUE FOR A FOLLOW SOMEONE ELSE ASKED FOR: never « nobody follows this series ».
    expect(said[0]).not.toBe(i18next.t("verbs.acquisition.completionUnfollowed", { title: "Lucky", follow: i18next.t("panels.follow.offerFollow") }));
  });

  it("sends nothing for a series nobody follows, and never says it is searched", async () => {
    verbs.get("complete")?.("Lucky", { dataset: {} });
    await vi.advanceTimersByTimeAsync(20);
    expect(sent).toEqual([]);
    expect(said).toEqual([i18next.t("verbs.acquisition.completionUnfollowed", { title: "Lucky", follow: i18next.t("panels.follow.offerFollow") })]);
  });
});

describe("the words of a series nobody follows (row 836, L1)", () => {
  it("name the panel's own « Suivre », read from the catalogue", () => {
    const said = i18next.t("verbs.acquisition.completionUnfollowed", { title: "Lucky", follow: i18next.t("panels.follow.offerFollow") });
    expect(said).toContain(i18next.t("panels.follow.offerFollow"));
    expect(said).not.toContain("{{");
  });
});
