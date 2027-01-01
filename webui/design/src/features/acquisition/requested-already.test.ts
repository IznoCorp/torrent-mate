// A film already asked for, and a series the library holds, are said so by the « + » screen's card and panel, as by the sheet.
//
// WHAT MAKES THIS NON-VACUOUS. A film taken leaves the followed list while its download waits: its card in the search
// wore no mark and its panel offered « Ajouter », beside a sheet that said « téléchargée, non rangée ». The panel of a
// series the library holds said « Suivre » and nothing else.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import { producerFor } from "../../ui/panel/contract";
import type { QueueCard } from "../../lib/engine-queue";
import { liveCardOf } from "../../lib/film-request";
import { currentQueueQuery, type AcquisitionQueue } from "../../lib/queue";
import type { createQueryClient } from "../../lib/query-client";
import { beginVisit, setVisitMode } from "./add-visit";
import type { SearchResult, SearchResults } from "./types";

const held = vi.hoisted(() => ({ results: [] as unknown[], client: undefined as unknown }));

// THE ACCOUNT MAY ASK FOR A MEDIUM: what an add is offered to.
vi.mock("../../lib/account", async (original) => ({
  ...(await original<typeof import("../../lib/account")>()),
  heldRights: () => ({ id: "ada", holds: () => true, holdsAny: () => true }),
}));
vi.mock("./search-queries", () => ({
  searchResults: () => ({ total: held.results.length, shown: held.results.length, results: held.results } as SearchResults),
}));
vi.mock("../../lib/query-client", async (importActual) => {
  const actual = await importActual<typeof import("../../lib/query-client")>();
  const client = actual.createQueryClient();
  held.client = client;
  return { ...actual, sharedQueryClient: client };
});

const { resultCard } = await import("./result-card");
await import("./panel-add");

/** The card of a film downloaded and left by the triage. */
const card = (extra: object = {}) => ({
  title: "Avatar 5", kind: "movie", ids: { tmdb: 393209 }, season: null, episode: null, acquisitionId: "wanted-139",
  ladder: [{ rung: "requested", state: "done" }, { rung: "arrived", state: "waiting", reason: "kept_for_seeding" }],
  ...extra,
}) as unknown as QueueCard;

const film = { title: "Avatar 5", kind: "movie", year: 2031, owned: false, followed: false, ids: { tmdb: 393209 }, poster: null } as unknown as SearchResult;
const show = { title: "The Dick Van Dyke Show", kind: "show", year: 1961, owned: true, followed: false, ids: { tvdb: 77041 }, poster: null } as unknown as SearchResult;

/** What the queue answers. */
function serve(...cards: QueueCard[]): void {
  (held.client as ReturnType<typeof createQueryClient>).setQueryData(currentQueueQuery().queryKey,
    { takeable: [], inFlight: cards, blocked: [], arrivals: [], outages: [] } as unknown as AcquisitionQueue);
}

/** The blocks of a result's panel, as one text, and its acts. */
function panelOf(result: SearchResult) {
  held.results = [result];
  const drawn = producerFor("add")?.("0", { held: () => undefined });
  const blocks = drawn?.blocs ?? [];
  return {
    words: JSON.stringify(blocks),
    acts: blocks.flatMap((bloc) => (bloc?.type === "actions" ? bloc.actions : []))
      .flatMap((act) => (act ? [act as unknown as { target: Record<string, unknown>; desactive?: boolean; text: string }] : [])),
  };
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  beginVisit();
  setVisitMode("follow");
  serve();
});

describe("a film already asked for, in the « + » screen", () => {
  it("wears the mark on its card, and its panel says where its request stands and leads to it", () => {
    serve(card());
    expect(resultCard(film, "0", [], true)).toContain(i18next.t("screens.add.alreadyRequested"));
    expect(resultCard(film, "0", [], true)).not.toContain("data-add=");
    const { words, acts } = panelOf(film);
    expect(words).toContain(i18next.t("screens.media.acquisitionNotFiled"));
    expect(acts.find((act) => "add" in act.target)).toMatchObject({ desactive: true, text: i18next.t("screens.add.alreadyRequested") });
    expect(acts.find((act) => "journey" in act.target)?.target).toEqual({ journey: "wanted-139" });
  });

  it("stays offered where nothing asks for it", () => {
    expect(resultCard(film, "0", [], true)).toContain("data-add=");
    expect(panelOf(film).acts.find((act) => "add" in act.target)?.desactive).toBe(false);
  });

  it("is never another film of the same title", () => {
    const twin = card({ title: "Avatar", ids: { tmdb: 19995 } });
    const queue = { takeable: [], inFlight: [twin], blocked: [], arrivals: [] } as unknown as AcquisitionQueue;
    expect(liveCardOf(queue, { title: "Avatar", kind: "movie", ids: { tmdb: 1 } })).toBeNull();
    expect(liveCardOf(queue, { title: "Avatar", kind: "movie", ids: { tmdb: 19995 } })).toBe(twin);
    expect(liveCardOf(queue, { title: "Avatar", kind: "movie" })).toBeNull();
  });
});

describe("a series the library holds, in the « + » screen's panel", () => {
  it("is said held, and may still be followed", () => {
    const { words, acts } = panelOf(show);
    expect(words).toContain(i18next.t("panels.add.ownedShow"));
    expect(acts.find((act) => "add" in act.target)?.desactive).toBe(false);
  });

  it("says nothing of the library where a folder is being identified", () => {
    setVisitMode("identify");
    expect(panelOf(show).words).not.toContain(i18next.t("panels.add.ownedShow"));
  });
});

// Following a show nobody holds asks for its every season, and nothing said so before the tap.
describe("a series the library does not hold, in the « + » screen's panel", () => {
  const unheld = { ...show, owned: false, title: "Silo", ids: { tvdb: 403245 } } as unknown as SearchResult;

  it("says that every season already out will be searched", () => {
    expect(panelOf(unheld).words).toContain(i18next.t("panels.add.unownedShow"));
    expect(panelOf(unheld).words).not.toContain(i18next.t("panels.add.ownedShow"));
    expect(panelOf(show).words).not.toContain(i18next.t("panels.add.unownedShow"));
    expect(panelOf(film).words).not.toContain(i18next.t("panels.add.unownedShow"));
  });

  it("says nothing of it where a folder is being identified", () => {
    setVisitMode("identify");
    expect(panelOf(unheld).words).not.toContain(i18next.t("panels.add.unownedShow"));
  });
});

// THE QUEUE UNREAD, « nothing asked for it » is no answer: neither the card nor the panel offers a second ask.
describe("a film found while the queue could not be read", () => {
  const client = () => held.client as ReturnType<typeof createQueryClient>;
  const unread = (state: object) => {
    client().removeQueries({ queryKey: currentQueueQuery().queryKey });
    client().getQueryCache().build(client(), { queryKey: currentQueueQuery().queryKey }).setState(state);
  };

  it.each([
    ["failed", { status: "error", error: new Error("down"), errorUpdateCount: 1 }],
    ["read again", { status: "pending", error: null, errorUpdateCount: 1, fetchStatus: "fetching" }],
  ])("is not offered as if nobody had asked for it (%s)", (_, state) => {
    unread(state);
    expect(resultCard(film, "0", [], true)).not.toContain("data-add=");
    const { words, acts } = panelOf(film);
    expect(acts.filter((act) => "add" in act.target)).toEqual([]);
    expect(words).toContain(i18next.t("screens.media.askWaitsForRead"));
  });

  it("is offered once the queue has answered", () => {
    expect(resultCard(film, "0", [], true)).toContain("data-add=");
    expect(panelOf(film).acts.filter((act) => "add" in act.target)).toHaveLength(1);
  });
});
