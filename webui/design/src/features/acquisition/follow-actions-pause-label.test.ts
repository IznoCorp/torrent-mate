// Row 817: the pause act of the follow panel says which way it toggles.
//
// One act pauses a follow and resumes a paused one. Its label was « Mettre en pause » (a film's « Ne plus
// chercher ») in both states, so on a follow already paused it named the opposite of what a tap does.
//
// WHAT MAKES THIS NON-VACUOUS. The label is read off the act the panel derives, for a show and a film, each active
// then paused; and the act's target is read beside it, the same in both states — only the words move.
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import FR from "../../i18n/fr.json";
import { secondaryActions } from "./follow-actions";
import type { FollowFacts } from "./follow-facts";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

// THE WORDS ARE READ FROM THE RESOURCES, never retyped: what is under test is which key each status draws.
const WORDS = FR.panels.follow;

const TITLE = "The Quiet Tin Orchard";
const KEY = "tvdb:424242";

/**
 * The pause act the panel offers a follow of one kind in one status.
 *
 * @param kind « show » or « movie ».
 * @param status The follow's status, as the contract names it.
 * @returns The act carrying the pause verb.
 */
function pauseAct(kind: string, status: string) {
  const facts = {
    follow: { title: TITLE, kind, status, ids: { tvdb: 424242 } },
    seasons: [], seasonsPending: false, catalogue: null, isFilm: kind === "movie", kindKnown: true, incomplete: false,
    isFollowed: true, inLibrary: false, stage: null, toTake: false, toResolve: false, toProfile: false,
    plexMatch: false, plexNotFound: false, tunnelError: false, errorMedium: null, setAsideMedium: null,
    resolveMedium: null, closure: null, journeyId: null, closureJourneyId: null, followKey: KEY,
    takeAcquisitionId: null, setAside: false, hasSheet: false, followOffer: null, fraction: null, origin: null,
    journey: TITLE,
  } as unknown as FollowFacts;
  const act = secondaryActions(facts).find((one) => one !== null && "pause" in (one.target ?? {}));
  if (act === null || act === undefined) throw new Error("the panel offers no pause act");
  return act;
}

describe("the pause act of the follow panel", () => {
  beforeAll(async () => {
    await i18next.changeLanguage("fr");
  });

  it("reads « Mettre en pause » on an active show and « Reprendre » on a paused one", () => {
    expect(pauseAct("show", "pending").text).toBe(WORDS.pauseSeries);
    expect(pauseAct("show", "disabled").text).toBe(WORDS.resumeSeries);
  });

  it("reads « Ne plus chercher » on an active film and « Reprendre la recherche » on a paused one", () => {
    expect(pauseAct("movie", "pending").text).toBe(WORDS.stopSearchingFilm);
    expect(pauseAct("movie", "disabled").text).toBe(WORDS.resumeSearchingFilm);
  });

  it("says two different things in the two states, for each kind", () => {
    expect(WORDS.resumeSeries).not.toBe(WORDS.pauseSeries);
    expect(WORDS.resumeSearchingFilm).not.toBe(WORDS.stopSearchingFilm);
  });

  it("carries the same verb and the same key in both states: only the words move", () => {
    expect(pauseAct("show", "disabled").target).toEqual(pauseAct("show", "pending").target);
    expect(pauseAct("movie", "disabled").target).toEqual(pauseAct("movie", "pending").target);
  });
});
