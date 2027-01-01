// A release whose kind nothing says draws as a film, never as a series (row 147).
//
// WHAT MAKES THIS NON-VACUOUS. The facts are read by `followFacts` from a queue held in the cache, and
// the card is the one the v1 server serves for a folder dropped by hand in the ingest directory — `kind:
// null`, no ids, no acquisition behind it. `isFilm` and `fraction` are what the panel's « Série · — épisodes »
// and « Aucune donnée de saison » were drawn from, and the two neighbours (a card that says « show », a
// library that says « show ») pin that only the unsaid kind moved.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import type { PanelCache } from "../../ui/panel/contract";
import { mediumCardMarkup } from "./card-markup";
import { followFacts } from "./follow-facts";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }) },
}));
vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  queueKey: (scenario: string) => ["queue", scenario],
  queueNow: () => ({ takeable: [], blocked: [], stuck: [], moving: [], settled: [], inFlight: [] }),
}));

const RELEASE = "Pluto.FRENCH.DVDRip.XviD-TMDEV";

/** The card the server serves for a folder dropped by hand in the ingest directory: its kind unsaid. */
function dropped(kind: QueueCard["kind"]): QueueCard {
  return {
    title: RELEASE, kind, ids: null, poster: null, season: null, episode: null, journeyId: null,
    acquisitionId: null, mediaId: "dddddddddddddddd",
    ladder: [{ rung: "arrived", state: "done", reason: null, at: 1 }, { rung: "identified", state: "blocked",
      reason: "ambiguous_identification", at: null }],
  } as unknown as QueueCard;
}

/** What the panel reads: the queue holding this card in « À traiter », no follow, a library that does not know it. */
function cacheOf(card: QueueCard, membershipKind: "movie" | "show" | null = null): PanelCache {
  const queue = { takeable: [], inFlight: [], blocked: [card], arrivals: [] };
  return {
    held: <Result,>(key: readonly unknown[]) => (key[0] === "queue" ? queue
      : JSON.stringify(key).includes("membership") ? { inLibrary: false, kind: membershipKind }
      : /status|season/i.test(JSON.stringify(key)) ? undefined : []) as Result,
  } as PanelCache;
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("the facts of a release whose kind nothing says", () => {
  it("reads it as a film, with no fraction to draw", () => {
    const facts = followFacts({ title: RELEASE, own: () => true }, cacheOf(dropped(null)));
    expect(facts?.follow.kind).toBe("movie");
    expect(facts?.isFilm).toBe(true);
    expect(facts?.fraction).toBeNull();
  });

  it("still reads a card the server says is a show as a series", () => {
    const facts = followFacts({ title: RELEASE, own: () => true }, cacheOf(dropped("show")));
    expect(facts?.isFilm).toBe(false);
  });

  it("still reads a series the library holds as one when its card says nothing", () => {
    const facts = followFacts({ title: RELEASE, own: () => true }, cacheOf(dropped(null), "show"));
    expect(facts?.isFilm).toBe(false);
  });
});

// A TMDB number names a film AND a show: a card whose kind nothing says opened the other one (the failed correction of
// a film out of the library led to the show of its number).
describe("the way to the sheet of a card that carries an identity", () => {
  const identified = (kind: QueueCard["kind"]) => ({ ...dropped(kind), ids: { tmdb: 548 } }) as unknown as QueueCard;

  /** The facts of a card's own panel, which its address names. */
  const factsOf = (card: QueueCard) => followFacts({ title: RELEASE, own: () => true, card } as never, cacheOf(card));

  it("is not offered where nothing says the kind", () => {
    const facts = factsOf(identified(null));
    expect(facts?.hasSheet).toBe(false);
    expect(facts?.sheetTarget).toEqual({});
  });

  it("carries the kind the card serves", () => {
    const facts = factsOf(identified("movie"));
    expect(facts?.hasSheet).toBe(true);
    expect(facts?.sheetTarget).toEqual({ provider: "tmdb", "provider-id": "548", kind: "movie" });
  });

  it("is no link on the card itself where nothing says the kind", () => {
    expect(mediumCardMarkup(identified(null) as never)).not.toContain("data-mediasheet");
    expect(mediumCardMarkup(identified("movie") as never)).toMatch(/data-mediasheet="[^"]*" data-provider="tmdb" data-provider-id="548" data-kind="movie"/);
  });
});

// The panel's stage of a one-off acquisition says what its card says (row 615, review finding 1).
describe("the stage of a one-off acquisition whose releases all failed the profile", () => {
  const rungs = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];

  /** A blocked acquisition card, asked once and not followed, that searched and found releases none passes. */
  function filteredOneOff(filtered: boolean): QueueCard {
    return {
      title: "LOLA", kind: "movie", ids: null, poster: null, season: null, episode: null, journeyId: null,
      acquisitionId: "acq-1", mediaId: null, foundNothing: true, allFiltered: filtered,
      requester: { via: "request" },
      ladder: rungs.map((rung, index) => ({ rung, state: index < 2 ? "done" : "pending", reason: null, at: null })),
    } as unknown as QueueCard;
  }

  it("names the profile, as its card does, never « rien trouvé »", () => {
    const facts = followFacts({ title: "LOLA", own: () => true }, cacheOf(filteredOneOff(true)));
    expect(facts?.stage).toContain(i18next.t("surfaces.ladder.allFiltered"));
    expect(facts?.stage).not.toContain(i18next.t("surfaces.ladder.foundNothing"));
  });

  it("leads to the releases kept for a pick, whether or not the last search concluded", () => {
    const searchRefusals = { rawCount: 2, causes: [{ cause: "year", count: 2 }], acceptedAudio: ["VF"] };
    for (const served of [{}, { foundNothing: undefined, allFiltered: undefined }]) {
      const card = { ...filteredOneOff(true), ...served, searchRefusals } as unknown as QueueCard;
      expect(followFacts({ title: "LOLA", own: () => true }, cacheOf(card))?.toPick).toBe(true);
    }
    expect(followFacts({ title: "LOLA", own: () => true }, cacheOf(filteredOneOff(true)))?.toPick).toBe(false);
  });

  it("still says « rien trouvé » for a search that found nothing", () => {
    const facts = followFacts({ title: "LOLA", own: () => true }, cacheOf(filteredOneOff(false)));
    expect(facts?.stage).toContain(i18next.t("surfaces.ladder.foundNothing"));
  });
});

// The panel's « Abandonner » follows it: a folder set aside where the files are not the application's was moved.
describe("whether giving up a card moves its folder", () => {
  const stray = (fields: object) => ({
    ...dropped(null), journeyId: "journey-41", failedStep: "clean",
    failedReason: { code: "step.not_a_medium", params: { name: RELEASE, directory: "098-AUTRES" } },
    ladder: [{ rung: "scraped", state: "blocked", reason: "step_error", at: null }], ...fields,
  }) as unknown as QueueCard;
  const factsOf = (card: QueueCard) => followFacts({ title: RELEASE, own: () => true, card } as never, cacheOf(card));

  it("moves nothing for what is neither a film nor a show", () => {
    expect(factsOf(stray({}))?.abandonedInPlace).toBe(true);
  });

  it("sets aside a release a request brought, and any other step in error", () => {
    expect(factsOf(stray({ acquisitionId: "wanted-7" }))?.abandonedInPlace).toBe(false);
    expect(factsOf(stray({ failedReason: { code: "step.verify.blocked", params: {} } }))?.abandonedInPlace).toBe(false);
  });
});
