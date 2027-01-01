// « RÉCUPÉRER LA SAISON N » OVER EVERY ORDER THE ANSWERS CAN LAND IN, from the tap to the end of the search.
//
// A show just followed is verified for some seconds. Its follow, its completeness and its seasons are three reads, and
// any of them may answer first, or keep the answer of before. The act flashed whenever the follow said the search over
// before the two others had caught up (three shows in six, 2026-12-31). Every mix of the three is drawn here, on the
// media sheet and on the follow's panel.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import "../../i18n";
import { queueKey } from "../../lib/queue";
import { FOLLOWS_KEY } from "../../lib/query-keys";
import { asksOf, comingBySeason, completenessQuery, seasonsQuery, type FollowCompleteness, type SeasonsAnswer } from "../../lib/season-rows";
import { rendererFor } from "../../ui/panel/contract";

vi.mock("./season-unknown", () => ({ SeasonUnknown: () => null }));
vi.mock("./season-grab", () => ({ askForSeason: vi.fn() }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true, holdsAny: () => true }) }));
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => "",
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  useServerStateVersion: () => 0,
}));

const TITLE = "Kestrel";
const IDS = { tvdb: 7 };
const EIGHT = [1, 2, 3, 4, 5, 6, 7, 8];

/** The follow as the list holds it, at one instant. */
const follow = (status: string, extra: object = {}) => ({ title: TITLE, kind: "show", ids: IDS, status, requesters: [], ...extra });
const FOLLOWS = {
  tapped: follow("verifying"),
  waiting: follow("verifying", { searchUnderWay: "waiting" }),
  running: follow("verifying", { searchUnderWay: "running" }),
  partly: follow("acquiring", { searchUnderWay: "running", onItsWay: 8, onlyAsked: 8 }),
  endedNothing: follow("pending", { onItsWay: 8, onlyAsked: 8 }),
  endedTaken: follow("acquiring", { onItsWay: 8 }),
  endedIdle: follow("to_grab"),
};

/** The completeness, with how many of season 1 are on their way and of these only asked. */
const counted = (onItsWay: number, onlyAsked: number) => ({
  seasons: [{ season: 1, total: 8, owned: 0, announced: 0, queued: 0, setAside: 0, onItsWay, onlyAsked, episodes: [] }],
}) as unknown as FollowCompleteness;
const COMPLETENESS = { unread: undefined, before: counted(0, 0), asked: counted(8, 8), taken: counted(8, 0) };

/** The seasons read. */
const answered = (asked: boolean, searching: boolean, onItsWay: boolean, onlyAsked: boolean) => ({
  seasons: [], owned: {}, aired: { 1: 8 }, heldAired: { 1: 0 }, tally: null, offCatalogue: {}, missing: { 1: EIGHT },
  asked: asked ? [1] : [], searching: searching ? [1] : [],
  onItsWay: onItsWay ? { 1: EIGHT } : {}, onlyAsked: onlyAsked ? { 1: EIGHT } : {},
}) as unknown as SeasonsAnswer;
const SEASONS = {
  before: answered(false, false, false, false),
  searching: answered(true, true, true, true),
  nothing: answered(true, false, true, true),
  taken: answered(false, false, true, false),
};

type Instant = [keyof typeof FOLLOWS, keyof typeof COMPLETENESS, keyof typeof SEASONS];
type Failed = { completeness?: boolean; seasons?: boolean; follows?: boolean };

/** Season 1's card in the queue, while a pass searches it. */
const CARD = {
  title: TITLE, kind: "show", ids: IDS, season: 1, episode: null, trigger: "manual", absorbedBy: null,
  ladder: [{ rung: "requested", state: "done", at: null }, { rung: "searched", state: "now", at: null }],
};

/** Whether each surface offers the take at one instant. */
async function offered([held, count, read]: Instant, failed: Failed = {}, cards: object[] = []): Promise<boolean[]> {
  const { SeasonList } = await import("./season-list");
  await import("./panel-seasons");
  const one = FOLLOWS[held];
  const completeness = COMPLETENESS[count];
  const catalogue = SEASONS[read];
  const client = new QueryClient();
  client.setQueryData(queueKey(""), { takeable: [], blocked: [], inFlight: cards, arrivals: [], outages: [] });
  client.setQueryData([...FOLLOWS_KEY, ""], [one]);
  client.setQueryData(seasonsQuery("tvdb", "7", "show").queryKey, catalogue);
  if (completeness !== undefined) client.setQueryData(completenessQuery(TITLE, "tvdb:7").queryKey, completeness);
  const fail = (queryKey: readonly unknown[]) => client.getQueryCache().find({ queryKey, exact: true })
    ?.setState({ status: "error", error: new Error("refused") });
  if (failed.follows) fail([...FOLLOWS_KEY, ""]);
  if (failed.completeness) fail(completenessQuery(TITLE, "tvdb:7").queryKey);
  const draw = (node: ReturnType<typeof createElement>) =>
    renderToStaticMarkup(createElement(QueryClientProvider, { client }, node)).includes("data-grab-season");
  const sheet = draw(createElement(SeasonList, {
    followed: true,
    followUnread: false,
    asks: asksOf(completeness, catalogue, failed.seasons, failed.follows ? undefined : one, failed.completeness),
    coming: comingBySeason(completeness, catalogue),
    followTitle: TITLE,
    title: TITLE,
    sheet: { ids: IDS, seasons: [], episodes: {} },
    sheetInFlight: false,
    failed: false,
    ownershipKnown: true,
    seasons: [[1, 8, 0]],
    owned: {},
    offCatalogue: {},
    owns: false,
    catalog: [{ number: 1, episodes: 8, airDate: "2020-01-01" }],
  }));
  const panel = draw(rendererFor("saisons")!({ type: "saisons", follow: one, seasons: [[1, 8, 0]] }) as never);
  return [sheet, panel];
}

/** Every mix of the three reads of one story, each with whether the take is then due. */
function instants(
  follows: Instant[0][], counts: Instant[1][], reads: Instant[2][], due: (at: Instant) => boolean,
): [string, Instant, boolean][] {
  return follows.flatMap((one) => counts.flatMap((count) => reads.map((read) => {
    const at: Instant = [one, count, read];
    return [at.join(" / "), at, due(at)] as [string, Instant, boolean];
  })));
}

describe("the search finds nothing: offered only once the season is known to have found nothing", () => {
  it.each(instants(
    ["tapped", "waiting", "running", "partly", "endedNothing"], ["unread", "before", "asked"],
    ["before", "searching", "nothing"],
    ([one, count, read]) => read === "nothing" && (count === "asked" || (one !== "endedNothing" && one !== "partly")),
  ))("%s", async (_, at, due) => {
    expect(await offered(at)).toEqual([due, due]);
  });
});

describe("the search takes a release: never offered", () => {
  it.each(instants(
    ["tapped", "waiting", "running", "endedTaken"], ["unread", "before", "taken"], ["before", "searching", "taken"],
    () => false,
  ))("%s", async (_, at, due) => {
    expect(await offered(at)).toEqual([due, due]);
  });
});

describe("the search asks nothing: offered once the follow says it is over", () => {
  it.each(instants(
    ["tapped", "waiting", "running", "endedIdle"], ["unread", "before"], ["before"], ([one]) => one === "endedIdle",
  ))("%s", async (_, at, due) => {
    expect(await offered(at)).toEqual([due, due]);
  });
});

// THE QUEUE IS A FOURTH READ, ahead of the seasons or behind them. Both stories were measured on a real application,
// the server's answers recorded beside the screen: a season asked with no card on the page stood as « waiting for the
// next search » while the seasons read itself said it searched.
describe("the queue lands apart from the seasons read", () => {
  type Step = [Instant, object[]];
  const story = async (steps: Step[]) => {
    const seen: boolean[][] = [];
    for (const [at, cards] of steps) seen.push(await offered(at, {}, cards));
    return seen;
  };
  const never = [false, false];
  const due = [true, true];

  it("the verification ends before the queue brings its cards", async () => {
    expect(await story([
      [["running", "before", "searching"], []],
      [["running", "asked", "searching"], []],
      [["endedNothing", "asked", "searching"], []],
      [["endedNothing", "asked", "searching"], [CARD]],
      [["endedNothing", "asked", "nothing"], []],
    ])).toEqual([never, never, never, never, due]);
  });

  it("one season's search ends: the card leaves before the seasons read says it, and the act shows once", async () => {
    expect(await story([
      [["partly", "asked", "searching"], [CARD]],
      [["partly", "asked", "searching"], []],
      [["endedIdle", "asked", "before"], []],
      [["endedIdle", "before", "before"], []],
    ])).toEqual([never, never, never, due]);
  });
});

describe("a read that failed never hides the take for ever", () => {
  it("offers it over a completeness of before that will not catch up", async () => {
    expect(await offered(["endedNothing", "before", "nothing"], { completeness: true })).toEqual([true, true]);
  });

  it("offers it over a follow of before that still says searched", async () => {
    expect(await offered(["running", "before", "before"], { follows: true })).toEqual([true, true]);
  });
});
