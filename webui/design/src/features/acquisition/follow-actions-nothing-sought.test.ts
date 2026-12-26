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

  it("draws the pause with the pause glyph, not the cross", () => {
    const pause = secondaryActions(facts("pending")).find((act) => act !== null && "pause" in (act.target ?? {}));
    expect(pause?.icone).toBe("pause");
  });
});
