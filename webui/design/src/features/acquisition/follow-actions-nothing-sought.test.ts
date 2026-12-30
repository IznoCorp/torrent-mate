// What the follow panel offers a follow that is paused, or that wants nothing.
//
// WHAT MAKES THIS NON-VACUOUS. The panel led every follow with the search act and offered every follow the
// releases door: a paused or a complete series was told its search was queued — the engine ran it idle and said
// so to nobody — and its releases screen could only answer empty (journeys of 2026-12-25). The acts are read off
// what the panel derives, by their verbs.
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import FR from "../../i18n/fr.json";
import { primaryAction, secondaryActions } from "./follow-actions";
import type { FollowFacts } from "./follow-facts";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

const WORDS = FR.panels.follow;
const TITLE = "The Quiet Tin Orchard";

/** The facts of a followed series in one status. */
function facts(status: string, extra: Partial<FollowFacts> = {}): FollowFacts {
  return {
    follow: { title: TITLE, kind: "show", status, ids: { tvdb: 424242 } },
    seasons: [], seasonsPending: false, catalogue: null, isFilm: false, kindKnown: true, incomplete: false,
    isFollowed: true, inLibrary: true, stage: null, toTake: false, toResolve: false, toProfile: false,
    plexMatch: false, plexNotFound: false, tunnelError: false, errorMedium: null, setAsideMedium: null,
    resolveMedium: null, closure: null, journeyId: null, closureJourneyId: null, followKey: "tvdb:424242",
    takeAcquisitionId: null, setAside: false, hasSheet: true, followOffer: null, fraction: null, origin: null,
    journey: null, ...extra,
  } as unknown as FollowFacts;
}

/** The verbs of the acts a list carries. */
const verbs = (acts: ({ target?: Record<string, unknown> } | null)[]) =>
  acts.flatMap((act) => Object.keys(act?.target ?? {}));

describe("the follow panel of a follow that is not searched", () => {
  beforeAll(async () => {
    await i18next.changeLanguage("fr");
  });

  it("leads a paused follow with its resume, never with a search", () => {
    const lead = primaryAction(facts("disabled"));
    expect(lead?.text).toBe(WORDS.resumeSeries);
    expect(Object.keys(lead?.target ?? {})).toContain("pause");
    expect(Object.keys(lead?.target ?? {})).not.toContain("sheetprim");
  });

  it("does not offer the resume twice on a paused follow", () => {
    const paused = facts("disabled");
    expect(verbs(secondaryActions(paused)).filter((verb) => verb === "pause")).toEqual([]);
  });

  it("offers a film another one came for no search that would open nothing", () => {
    const strayed = facts("unverified", { isFilm: true });
    strayed.follow = { ...strayed.follow, kind: "movie", answeredBy: "Quiet Quay (2019)" };
    const offered = verbs([primaryAction(strayed), ...secondaryActions(strayed)]);
    expect(offered).not.toContain("sheetprim");
    expect(offered).not.toContain("releases");
    expect(offered).toContain("mediasheet");
  });

  it.each(["up_to_date", "ended"])("leads a follow that is %s to its sheet, never to a search", (status) => {
    const lead = primaryAction(facts(status));
    expect(lead?.text).toBe(WORDS.seeSheet);
    expect(Object.keys(lead?.target ?? {})).toEqual(["mediasheet"]);
  });

  it.each(["up_to_date", "ended"])("does not offer the releases of a follow that is %s, nor its sheet twice", (status) => {
    const offered = verbs(secondaryActions(facts(status)));
    expect(offered).not.toContain("releases");
    expect(offered).not.toContain("mediasheet");
    // THE PROFILE STAYS: it holds for the episodes still to come.
    expect(offered).toContain("profile");
  });

  it.each(["pending", "to_grab", "unverified"])("still leads a follow that is %s with its search, and offers its releases", (status) => {
    expect(Object.keys(primaryAction(facts(status))?.target ?? {})).toContain("sheetprim");
    expect(verbs(secondaryActions(facts(status)))).toContain("releases");
  });

  it("offers the releases of a complete follow whose series is incomplete in the library", () => {
    expect(verbs(secondaryActions(facts("up_to_date", { incomplete: true })))).toContain("releases");
  });

  /** The facts of a followed film the server serves with a release still ahead. */
  const awaited = (release: { releaseDate?: string; releaseUndated?: boolean }) => {
    const base = facts("pending", { isFilm: true });
    return { ...base, follow: { ...base.follow, kind: "movie", ...release } } as FollowFacts;
  };

  // THE MATTER: « Avatar 5 », announced for 2031, was searched and took « Avatar » of 2009.
  it.each([
    ["announced with no date", { releaseUndated: true }],
    ["out in years", { releaseDate: "2031-12-19" }],
  ])("offers neither a search nor a choice of release of a film %s", (_, release) => {
    const film = awaited(release);
    expect(Object.keys(primaryAction(film)?.target ?? {})).toEqual(["mediasheet"]);
    expect(verbs(secondaryActions(film))).not.toContain("releases");
    // ITS PROFILE AND ITS REMOVAL STAY: they hold for the day it is out.
    expect(verbs(secondaryActions(film))).toEqual(expect.arrayContaining(["profile", "remove"]));
  });

  it("still offers the search of a film out within the month", () => {
    vi.useFakeTimers({ now: new Date("2026-12-27T10:00:00Z") });
    try {
      expect(Object.keys(primaryAction(awaited({ releaseDate: "2027-01-10" }))?.target ?? {})).toContain("sheetprim");
    } finally {
      vi.useRealTimers();
    }
  });

  // THE DEAD ENDS READ ON THE PREPROD: the releases screen said nothing was being acquired, the profile that the
  // medium is not followed.
  it("offers a held series nobody follows neither another release nor a quality profile", () => {
    const offered = verbs(secondaryActions(facts("to_grab", { isFollowed: false, incomplete: true, followKey: null })));
    expect(offered).not.toContain("releases");
    expect(offered).not.toContain("profile");
    expect(offered).toContain("mediasheet");
  });

  it("draws the pause with the pause glyph, not the cross", () => {
    const pause = secondaryActions(facts("pending")).find((act) => act !== null && "pause" in (act.target ?? {}));
    expect(pause?.icone).toBe("pause");
  });
});
