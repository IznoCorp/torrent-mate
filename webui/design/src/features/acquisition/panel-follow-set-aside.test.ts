// The follow panel says what the search that took a release refused beside it.
//
// WHAT THIS HOLDS. A film was taken under the cost limits: the one release under the size ceiling was kept, and no
// screen said the ceiling had refused the others (film journey of 2026-12-26). The follow now serves
// `searchSetAside`, and its panel words the two cost limits of it, each with its figure.
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../../lib/unit-words";
import i18next from "i18next";
import { producerFor, type PanelCache } from "../../ui/panel/contract";
import { setAsideSentence } from "../../lib/follow-outcome";
import type { FollowFacts } from "./follow-facts";
import "./panel-follow";

const facts = vi.hoisted(() => ({ value: null as unknown }));

vi.mock("./follow-facts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./follow-facts")>()),
  followFacts: () => facts.value,
}));

/** A followed film whose release is on its way, with what its search set aside (or nothing). */
function taken(searchSetAside: unknown): FollowFacts {
  return {
    follow: {
      title: "An Invented Film", kind: "movie", status: "pending", year: 2026, requesters: undefined, ids: { tmdb: 9 },
      poster: null, searches: 1, ...(searchSetAside === undefined ? {} : { searchSetAside }),
    } as never,
    seasons: [], seasonsPending: false, catalogue: null, isFilm: true, incomplete: false, isFollowed: true, inLibrary: false,
    stage: null, toTake: false, toResolve: false, plexMatch: false, tunnelError: false, failures: [], closure: null,
    setAside: false, hasSheet: true, journeyId: null, closureJourneyId: null, followKey: "tmdb:9", takeAcquisitionId: null,
  } as unknown as FollowFacts;
}

/** The notes of the follow panel, as it opens over the facts. */
function notes(): string[] {
  const panel = producerFor("media")?.("An Invented Film", { held: () => undefined } as unknown as PanelCache) as
    { blocs?: ({ type: string; text?: string } | null)[] } | null;
  return (panel?.blocs ?? []).flatMap((block) => (block?.type === "note" && block.text ? [block.text] : []));
}

beforeEach(async () => {
  facts.value = null;
  await i18next.changeLanguage("fr");
});

describe("what the search that took a release set aside", () => {
  const aboveCeiling = { rawCount: 3, causes: [{ cause: "over_size", count: 2 }], acceptedAudio: ["VF"], maxReleaseSizeDecimalGigabytes: 1.5 };

  it("is said on the follow's panel, with the ceiling", () => {
    facts.value = taken(aboveCeiling);
    // french-ok: the rendered sentence
    expect(notes()).toContain("Laissées de côté par la dernière recherche : 2 releases au-dessus de la taille maximale (1,5 Go).");
  });

  it("names both limits, each with its figure", () => {
    const sentence = setAsideSentence({
      searchSetAside: {
        rawCount: 4,
        causes: [{ cause: "over_size", count: 2 }, { cause: "not_freeleech", count: 1 }],
        acceptedAudio: ["VF"],
        maxReleaseSizeDecimalGigabytes: 1.5,
        freeleechOnlyTrackers: ["c411"],
      },
    }, i18next.t);
    // french-ok: the rendered sentence
    expect(sentence).toBe("Laissées de côté par la dernière recherche : 2 releases au-dessus de la taille maximale (1,5 Go), 1 release hors freeleech sur C411.");
  });

  // THE CHOICE STANDS, AND WHAT IT WAS MADE WITHOUT IS SAID: it was in the log alone.
  it("names the tracker that did not answer the search that chose, refused releases or not", () => {
    facts.value = taken({ rawCount: 1, causes: [], acceptedAudio: ["VF"], unansweredTrackers: ["C411"] });
    // french-ok: the rendered sentence
    expect(notes()).toContain("C411 n'a pas répondu à la dernière recherche\u00a0: ses releases n'ont pas été comparées.");
  });

  it("names it on the panel of a one-off too, off its card's own ladder", () => {
    facts.value = {
      ...taken(undefined), isFollowed: false,
      acquisitionCard: { title: "An Invented Film", ladder: [{ rung: "grabbed", state: "done", at: 1, unansweredTrackers: ["C411", "V3X"] }] },
    } as unknown as FollowFacts;
    expect(notes()).toContain(i18next.t("screens.acquisition.unanswered", { count: 2, trackers: "C411, V3X" }));
  });

  it("says nothing of the trackers where all answered", () => {
    facts.value = taken(aboveCeiling);
    expect(notes().some((text) => text.includes("répondu"))).toBe(false); // french-ok: the rendered word
  });

  it("says nothing where the search set nothing aside, or only for a cause that is no cost limit", () => {
    facts.value = taken(undefined);
    expect(notes().some((text) => text.includes("dernière recherche"))).toBe(false); // french-ok: the rendered words
    expect(setAsideSentence({ searchSetAside: { rawCount: 2, causes: [{ cause: "language", count: 1 }], acceptedAudio: ["VF"] } }, i18next.t)).toBeNull();
  });
});
