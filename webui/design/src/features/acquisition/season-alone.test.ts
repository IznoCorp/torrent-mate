// A season with no pack, its episodes found one by one: every surface says the same words, offers « Prendre les
// épisodes » and leaves a way out, followed or not; the tap sends `takeSeasonEpisodes` once.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import { rightsOf, type Right } from "../../lib/rights";
import type { Schemas } from "../../lib/contract-schemas";
import type { QueueCard } from "../../lib/engine-queue";

const sent: string[] = [];
const said: string[] = [];

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  read: async () => [],
  send: async (method: string, address: string) => {
    sent.push(`${method} ${address}`);
    return { absorbedCount: 10, reused: false, runUid: null };
  },
  isRequestFailure: () => false,
  sharedQueryClient: { getQueriesData: () => [], invalidateQueries: async () => undefined },
}));
vi.mock("../../lib/shell-doors", () => ({
  dialog: { open: () => undefined },
  toast: { show: ({ message }: { message: string }) => said.push(message) },
  panel: { redraw: () => undefined, close: () => undefined },
  icons: { trash: "trash", check: "check" },
  followedTitles: () => [],
}));

const { costDoor, filteredWord, refusalVerdict, refusedByProfile } = await import("../../lib/follow-outcome");
const { seasonAloneNote, takeSeasonEpisodes } = await import("../../lib/season-episodes");
const { todoFeet } = await import("./todo-feet");

const ME = "me";
const REFUSALS: Schemas["SearchRefusals"] = {
  rawCount: 8,
  causes: [{ cause: "language", count: 8 }],
  acceptedAudio: ["VF"],
  episodesAlone: {
    found: [1, 2, 3, 4, 5, 6, 7, 8], missing: [9, 10], causes: [{ cause: "language", count: 2 }],
    byEpisodesAt: Date.UTC(2027, 0, 31, 12) / 1000,
  },
};
const card = (via: string) => ({
  title: "Silo", kind: "show", season: 2, episode: null, journeyId: null, ids: { tvdb: 123 },
  requesters: [{ id: ME, via }], ladder: [], foundNothing: true, allFiltered: true, searchRefusals: REFUSALS,
} as unknown as QueueCard);
const account = (...rights: Right[]) => rightsOf({
  id: ME, name: "me", email: "me@example.invalid", avatar: "",
  role: { id: "r", name: "r", kind: "ordinary", rights } as Schemas["Role"],
  signInKind: "plex", language: "fr", forbiddenWrites: [],
});
const RIGHTS = account("acquisition.pilot.own", "acquisition.follow");
const labels = (feet: ReturnType<typeof todoFeet>) => [feet].flat().map((foot) => foot?.label);

beforeEach(async () => {
  sent.length = 0;
  said.length = 0;
  await i18next.changeLanguage("fr");
});

describe("the words", () => {
  it("say there is no whole season and how many episodes are apart, never the profile", () => {
    expect(refusalVerdict(REFUSALS, i18next.t)).toBe("Pas de saison complète, 8 épisodes trouvés séparément");
    expect(filteredWord(REFUSALS, i18next.t)).toBe("pas de saison complète");
    expect(refusedByProfile({ searchRefusals: REFUSALS })).toBe(false);
    expect(costDoor(REFUSALS, i18next.t)).toBeNull();
  });

  it("say which are missing, why, and until when the season waits", () => {
    const note = seasonAloneNote(card("request"));
    expect(note).toContain("2 épisodes manquent (E09, E10)\u00a0: 2 ");
    expect(note).toContain("un par un à partir du");
  });
});

describe("« À traiter »", () => {
  it("offers to take the episodes, and to give a one-off request up", () => {
    expect(labels(todoFeet(card("request"), RIGHTS))).toEqual(["Prendre les épisodes", "Abandonner la demande"]);
  });

  it("offers the same to a followed show, whose way out stops waiting for the season", () => {
    expect(labels(todoFeet(card("follow"), RIGHTS))).toEqual(["Prendre les épisodes", "Ne plus attendre cette saison"]);
  });

  it("offers nothing to take to an account that may not", () => {
    expect(labels(todoFeet(card("follow"), account()))).not.toContain("Prendre les épisodes");
  });
});

describe("the tap", () => {
  it("sends the gesture once, however often it is tapped, and says the outcome", async () => {
    await Promise.all([takeSeasonEpisodes("Silo", 2, "tvdb:123"), takeSeasonEpisodes("Silo", 2, "tvdb:123")]);

    expect(sent).toEqual(["POST /api/v1/acquisition/follows/tvdb%3A123/seasons/2/episodes"]);
    expect(said).toEqual(["Saison 2 de «\u00a0Silo\u00a0»\u00a0: 10 épisodes demandés séparément."]);
  });
});
