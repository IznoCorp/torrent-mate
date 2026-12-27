// The follow panel's « Profil de qualité » and « Re-scraper » carry their medium's identity beside the verb.
//
// WHAT MAKES THIS NON-VACUOUS. Both acts carried the title alone: the quality screen found its follow again by that
// title and the rescrape asked the cache which medium the title names — with two media of one title, the first.
// The targets are read off the acts the panel offers.
import { describe, expect, it, vi } from "vitest";
import { secondaryActions } from "./follow-actions";
import type { FollowFacts } from "./follow-facts";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

const TITLE = "The Quiet Tin Orchard";
const KEY = "tvdb:424242";

/**
 * The act the panel offers under one verb.
 *
 * @param verb The verb the act's target carries.
 * @param over What differs from a followed show being acquired.
 * @returns The act's target.
 */
function targetOf(verb: string, over: Record<string, unknown> = {}): Record<string, unknown> {
  const facts = {
    follow: { title: TITLE, kind: "show", status: "acquiring", ids: { tvdb: 424242, tmdb: 7 } },
    seasons: [], seasonsPending: false, catalogue: null, isFilm: false, kindKnown: true, incomplete: false,
    isFollowed: true, inLibrary: false, stage: null, toTake: false, toResolve: false, toProfile: false,
    plexMatch: false, plexNotFound: false, tunnelError: false, errorMedium: null, setAsideMedium: null,
    resolveMedium: null, closure: null, journeyId: null, closureJourneyId: null, followKey: KEY,
    takeAcquisitionId: null, setAside: false, hasSheet: false, followOffer: null, fraction: null, origin: null,
    journey: TITLE, ...over,
  } as unknown as FollowFacts;
  const act = secondaryActions(facts).find((one) => one !== null && verb in (one.target ?? {}));
  if (act === null || act === undefined) throw new Error(`the panel offers no ${verb} act`);
  return act.target as Record<string, unknown>;
}

describe("the follow panel's doors", () => {
  it("opens the quality profile with the follow's key beside the title", () => {
    expect(targetOf("profile")).toEqual({ profile: TITLE, "follow-key": KEY });
  });

  it("asks the rescrape with the medium's provider, identifier and kind beside the title", () => {
    expect(targetOf("rescrape", {
      inLibrary: true, hasSheet: true, sheetTarget: { provider: "tvdb", "provider-id": "424242", kind: "show" },
    })).toEqual({
      rescrape: TITLE, provider: "tvdb", "provider-id": "424242", kind: "show",
    });
  });
});
