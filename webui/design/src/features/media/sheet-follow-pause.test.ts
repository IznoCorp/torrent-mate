// A followed show's sheet pauses and resumes its follow, by the act of Acquisition › Suivis.
//
// WHAT MAKES THIS NON-VACUOUS. The real screen is rendered over the follows the stores hold: the sheet of a show held
// and followed offered « Supprimer de la médiathèque » and nothing for its follow. The act is read off the button, by
// the verb and the key Suivis sends, for a follow at work and a paused one, and by who asked for it.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider, type UseQueryResult } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";

const world = vi.hoisted(() => ({ kind: "show", owned: true, held: null as string[] | null }));

/** A read that has landed, as the query hooks report it. */
const landed = (data: unknown) =>
  ({ isError: false, isPending: false, isFetching: false, isPlaceholderData: false, data, error: null, refetch: vi.fn() }) as unknown as UseQueryResult;

vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ provider: "tvdb", id: "424242" }) }));
vi.mock("../../lib/store-access", () => ({ useStoreContent: () => 0 }));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }) }));
vi.mock("../../lib/account", async (importOriginal) => {
  const holds = (right: string) => world.held === null || world.held.includes(right);
  return {
    ...(await importOriginal<typeof import("../../lib/account")>()),
    useRights: () => ({ known: true, id: "alice", holds, holdsAny: (asked: string[]) => asked.some(holds) }),
  };
});
vi.mock("./media-hero", () => ({ MediaHero: () => null }));
vi.mock("./media-cast", () => ({ MediaCast: () => null }));
vi.mock("./media-library-facts", () => ({ MediaLibraryFacts: () => null }));
vi.mock("../acquisition/decision-block", () => ({ DecisionBlock: () => null }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useMediaSheet: () => landed({
    kind: world.kind, title: TITLE, year: 2031, owned: world.owned, ids: { tvdb: 424242 }, seasons: [], episodes: {},
  }),
  useMediaSeasons: () => landed({ seasons: [], owned: {}, aired: {} }),
  useFollowCompleteness: () => landed(undefined),
}));

const TITLE = "The Quiet Tin Orchard";
const ALICE = { id: "alice", name: "Alice" };
const BOB = { id: "bob", name: "Bob" };
const FOLLOW = { title: TITLE, ids: { tvdb: 424242 }, kind: "show", status: "up_to_date", requesters: [ALICE] };
const EVERY_RIGHT = null;

/** The sheet as it is drawn over these follows. */
async function sheetOf(follows: unknown[]): Promise<string> {
  const { MediaScreen } = await import("./media-screen");
  const { offeredPauses } = await import("../acquisition/follow-pause");
  const { useRights } = await import("../../lib/account");
  void i18next.changeLanguage("fr");
  const client = new QueryClient();
  client.setQueryData(["/api/v1/decisions/"], { pending: [], settled: [] });
  return renderToStaticMarkup(createElement(
    QueryClientProvider, { client },
    createElement(MediaScreen, {
      readFollows: () => follows, crossSeed: () => null, followPauses: (follow) => offeredPauses(follow, useRights()),
    }),
  ));
}

/** The sheet's buttons about its follow: the verb each sends, what it carries and its words. */
async function pauses(follows: unknown[]): Promise<{ verb: string; subject: string; key: string | undefined; said: string }[]> {
  const html = await sheetOf(follows);
  return [...html.matchAll(/<button([^>]*)>(.*?)<\/button>/g)].flatMap(([, attributes = "", inside = ""]) => {
    const verb = /data-(pause|pause-own)="([^"]*)"/.exec(attributes);
    if (verb === null) return [];
    return [{
      verb: verb[1] ?? "", subject: verb[2] ?? "", key: /data-follow-key="([^"]*)"/.exec(attributes)?.[1],
      said: inside.replace(/<[^>]*>/g, "").trim(),
    }];
  });
}

const WORDS = fr.panels.follow;

describe("the pause of a followed show, on its sheet", () => {
  beforeEach(() => Object.assign(world, { kind: "show", owned: true, held: EVERY_RIGHT }));

  it.each([
    ["at work", "up_to_date", WORDS.pauseSeries],
    ["paused", "disabled", WORDS.resumeSeries],
  ])("is Suivis's own act, saying which way it goes, for a follow %s", async (_label, status, said) => {
    expect(await pauses([{ ...FOLLOW, status }])).toEqual([{ verb: "pause", subject: TITLE, key: "tvdb:424242", said }]);
  });

  it("is offered on a followed show the library does not hold", async () => {
    world.owned = false;
    expect(await pauses([FOLLOW])).toHaveLength(1);
  });

  it("is the account's own beside another asker's, as its panel offers it", async () => {
    world.held = ["acquisition.follow", "acquisition.pause.own", "library.read"];
    expect(await pauses([{ ...FOLLOW, requesters: [ALICE, BOB] }])).toEqual([
      { verb: "pause-own", subject: `${TITLE}|true`, key: "tvdb:424242", said: WORDS.pauseOwn + WORDS.lastToPause.replaceAll("'", "&#x27;") },
    ]);
  });

  it("is absent for a show nobody follows, a film, and an account that may not pause it", async () => {
    expect(await pauses([])).toEqual([]);
    world.kind = "movie";
    expect(await pauses([{ ...FOLLOW, kind: "movie" }])).toEqual([]);
    world.kind = "show";
    world.held = ["library.read", "acquisition.follow", "acquisition.pause.own"];
    expect(await pauses([{ ...FOLLOW, requesters: [BOB] }])).toEqual([]);
  });
});

// ONE FOLLOW, SEVERAL FOLLOWERS (operator, 2026-12-30).
describe("the sheet of a show others follow", () => {
  beforeEach(() => Object.assign(world, { kind: "show", owned: true, held: EVERY_RIGHT }));

  it.each([true, false])("says who, and offers to follow it too (held: %s)", async (owned) => {
    world.owned = owned;
    const html = await sheetOf([{ ...FOLLOW, requesters: [BOB] }]);
    expect(html).toContain("Suivi par Bob.");
    expect(html.match(/data-follow="/g)).toHaveLength(1);
    expect(html).toContain("Suivre aussi");
  });

  it("joins the follow under its own title, not the folder's", async () => {
    const html = await sheetOf([{ ...FOLLOW, title: "The Orchard, as followed", requesters: [BOB] }]);
    expect(html).toContain('data-follow="The Orchard, as followed"');
  });

  it("offers it no more once followed, and says with whom", async () => {
    const html = await sheetOf([{ ...FOLLOW, requesters: [BOB, ALICE] }]);
    expect(html).not.toContain("data-follow=\"");
    expect(html).toContain("Vous le suivez avec Bob.");
  });
});
