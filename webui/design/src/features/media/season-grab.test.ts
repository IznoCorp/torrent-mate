// A season's ask says where it went — held on the committed words (B-562).
//
// WHAT MAKES THIS NON-VACUOUS. The same answer is given for a followed show and
// for one nobody follows, so the only thing that can tell the two sentences apart
// is the follow the verb reads; the followed leg holds the count sentence, the
// one-off leg the sentence naming « En cours », and each names its key's text.
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { QueryClient } from "@tanstack/react-query";
import { flightOf } from "../../lib/acts-in-flight";
import i18next from "../../lib/unit-words";
import { seasonAskKey } from "./season-ask-key";

const shown: string[] = [];
let followed: string[] = [];
let absorbed = 23;
let reused = false;
let refused: { status: number; code: string } | null = null;

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  isRequestFailure: (failure: unknown) => failure === refused,
  send: async () => {
    if (refused !== null) throw refused;
    return { season: 5, absorbedCount: absorbed, queued: false, reused, runUid: null };
  },
}));

// THE KEY CROSSING is the module `lib/follow-key.test.ts` proves; here it answers a key, so the verb's own words are what is read.
vi.mock("../../lib/follow-key", () => ({
  followKeyOfTitle: async () => "tvdb:1",
  followSegment: encodeURIComponent,
}));
vi.mock("../../lib/shell-doors", () => ({
  panel: undefined,
  toast: { show: ({ message }: { message: string }) => shown.push(message) },
  get followedTitles() {
    return () => followed;
  },
}));

const { askForSeason, grabSeason } = await import("./season-grab");

describe("grabSeason's sentence", () => {
  beforeEach(() => {
    shown.length = 0;
    absorbed = 23;
  });

  it("says nothing was left to take of a season held whole, and points nowhere", async () => {
    followed = [];
    absorbed = 0;
    await grabSeason("Silo", 5, "tvdb:1");
    expect(shown).toEqual([i18next.t("verbs.media.seasonAskedNone", { season: 5, title: "Silo" })]);
  });

  it("says a one-off season ask went to « En cours », with its own words", async () => {
    followed = [];
    await grabSeason("Les Animaniacs", 5, "tvdb:1"); // french-ok: a media title, the fixture's own
    expect(shown).toEqual([
      i18next.t("verbs.media.seasonAskedOneOff", { season: 5, title: "Les Animaniacs" }), // french-ok: a media title
    ]);
    expect(shown[0]).toContain("« En cours »");
  });

  it("keeps the follow's count sentence for a followed show", async () => {
    followed = ["Silo"];
    await grabSeason("Silo", 5, "tvdb:1");
    expect(shown).toEqual([i18next.t("verbs.media.seasonAsked", { season: 5, count: 23, title: "Silo" })]);
  });
});

describe("a season asked again", () => {
  beforeEach(() => {
    shown.length = 0;
    absorbed = 3;
    followed = ["Silo"];
    return () => { reused = false; refused = null; };
  });

  it.each([
    { state: "searched in vain, so searched again", again: false, said: () => i18next.t("verbs.media.seasonAsked", { season: 5, count: 3, title: "Silo" }) },
    { state: "queued, being searched or downloading", again: true, said: () => i18next.t("verbs.media.seasonAlreadyAsked", { season: 5, title: "Silo" }) },
  ])("$state: says what the server did", async ({ again, said }) => {
    reused = again;
    await grabSeason("Silo", 5, "tvdb:1");
    expect(shown).toEqual([said()]);
  });

  it("paused by its followers: says the pause, and that nothing was searched", async () => {
    refused = { status: 409, code: "follow.paused" };
    await grabSeason("Silo", 5, "tvdb:1");
    expect(shown).toEqual([i18next.t("refusals.follow.paused")]);
  });
});

describe("askForSeason", () => {
  it("keeps the season asked until the queue, which holds its card, is read again", async () => {
    let read = (): void => undefined;
    const client = {
      invalidateQueries: () => new Promise<void>((resolve) => { read = resolve; }),
      refetchQueries: () => Promise.resolve(),
      setQueryData: () => undefined, getQueryData: () => undefined, removeQueries: () => undefined,
    } as unknown as QueryClient;

    const ask = askForSeason(client, "Silo", 6, "tvdb:1");
    await new Promise((settled) => setTimeout(settled, 0));
    expect(shown.length).toBeGreaterThan(0);
    expect(flightOf(seasonAskKey("tvdb:1", 6))).toBeDefined();

    read();
    await ask;
    expect(flightOf(seasonAskKey("tvdb:1", 6))).toBeUndefined();
  });
});
