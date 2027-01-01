// From the ask to the count, a season says where it stands, on the sheet and in the follow's panel alike.
//
// THE OPERATOR, preprod, 2026-12-30, five seasons on their way: « Récupérer la saison 3 » offered while season 3 was
// downloading, « 10 manquants » and « Manquants : E01–E10 » beside « Demandée », the finished name of a step still
// running, and a season stopped said « rangé ». One line a stage here, read on both surfaces from one queue answer. // french-ok: operator verbatim
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { rungName } from "../../lib/current-rung";
import { fly } from "../../lib/acts-in-flight";
import { seasonAskKey } from "./season-ask-key";
import type { QueueCard } from "../../lib/engine-queue";
import { queueKey } from "../../lib/queue";
import { asksOf, completenessQuery, seasonsQuery, type FollowCompleteness, type SeasonsAnswer } from "../../lib/season-rows";
import { mediaSheetQuery } from "../../lib/media-sheet";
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
const RUNGS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];

/**
 * The card of season 3, standing on one rung.
 *
 * @param rung The rung.
 * @param state How it stands there.
 * @param more What else the card says.
 * @returns The card.
 */
function season3(rung: string, state: string, more: Record<string, unknown> = {}): QueueCard {
  const at = RUNGS.indexOf(rung);
  const { reason, ...card } = more;
  return {
    title: TITLE, kind: "show", ids: { tvdb: 9001 }, season: 3, episode: null, acquisitionId: "7", journeyId: "j3",
    trigger: "manual",
    ladder: RUNGS.map((name, index) => ({
      rung: name, at: null, state: index < at ? "done" : index === at ? state : "pending",
      ...(index === at && reason !== undefined ? { reason } : {}),
    })),
    ...card,
  } as unknown as QueueCard;
}

type Bucket = "takeable" | "inFlight" | "arrivals" | "blocked";
/** What one count of the season says: brought by something, or held. */
type Read = { coming: boolean; held: number };
/** `card` null: its journey left the queue. `brings`: how many of its episodes come or are asked, where not all.  `listed`: what the seasons read says, where it is not of the count's instant. */
type Stage = { bucket: Bucket; card: QueueCard | null; coming: boolean; held?: number; says: string; listed?: Read; brings?: number };

const said = (rung: string, state: string) => rungName(rung, state);
const STAGES: Record<string, Stage> = {
  "asked, waiting its turn": { bucket: "inFlight", card: season3("searched", "pending"), coming: false, says: said("searched", "pending") },
  "searching": { bucket: "inFlight", card: season3("searched", "now"), coming: false, says: said("searched", "now") },
  "found, waiting to be taken": { bucket: "takeable", card: season3("grabbed", "pending"), coming: false, says: said("grabbed", "pending") },
  "downloading": { bucket: "inFlight", card: season3("downloading", "now"), coming: true, says: said("downloading", "now") },
  "sorting": { bucket: "arrivals", card: season3("arrived", "now"), coming: true, says: said("arrived", "now") },
  "filing": { bucket: "arrivals", card: season3("shelved", "now"), coming: true, says: said("shelved", "now") },
  "filed, checked, not counted yet": { bucket: "arrivals", card: season3("verified", "now"), coming: true, says: said("verified", "now") },
  "a check that lasts": { bucket: "arrivals", card: season3("verified", "waiting"), coming: true, says: said("verified", "waiting") },
  "stopped at the identification": { bucket: "arrivals", card: season3("identified", "blocked"), coming: true, says: said("identified", "blocked") },
  "stopped at the filing": { bucket: "blocked", card: season3("shelved", "blocked"), coming: true, says: said("shelved", "blocked") },
};
const NUMBERS = Array.from({ length: 10 }, (_, index) => index + 1);

type Asks = Pick<SeasonsAnswer, "asked" | "onlyAsked" | "searching" | "onItsWay">;

/** What one surface draws of a show of three seasons whose third is at a stage: one season held, one missing whole. */
async function drawn(
  surface: "sheet" | "panel", stage: Stage | null, status = "acquiring", asks: Asks = {}, stale: Asks = asks, inLibrary = true,
): Promise<string> {
  void i18next.changeLanguage("fr");
  const client = new QueryClient();
  const empty = { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [] };
  client.setQueryData(queueKey(""), stage?.card == null ? empty : { ...empty, [stage.bucket]: [stage.card] });
  const only = asks.onlyAsked?.[3]?.length;
  const coming = stage?.brings ?? (stage?.coming ? 10 : only);
  const held = stage?.held ?? 0;
  const listed = stage?.listed ?? { coming: coming !== undefined, held };
  const state = (number: number) => ({ episode: number, state: held > 0 ? "in_library" : stage?.coming ? "acquiring" : "to_grab" });
  const completeness = {
    followedId: "tvdb:9001", title: TITLE, kind: "show", source: "catalogue", providerCatalogEmpty: false,
    seasons: [
      { season: 3, total: 10, owned: held, queued: 0, announced: 0, episodes: NUMBERS.map(state), ...(coming ? { onItsWay: coming } : {}), ...(only ? { onlyAsked: only } : {}) },
      { season: 2, total: 10, owned: 0, queued: 0, announced: 0, episodes: NUMBERS.map((episode) => ({ episode, state: "to_grab" })) },
      { season: 1, total: 10, owned: inLibrary ? 10 : 0, queued: 0, announced: 0, episodes: NUMBERS.map((episode) => ({ episode, state: "in_library" })) },
    ],
  } as unknown as FollowCompleteness;
  const seasons: [number, number, number][] = [[3, 10, held], [2, 10, 0], [1, 10, inLibrary ? 10 : 0]];
  const answer = {
    aired: { 3: 10, 2: 10, 1: 10 }, owned: { ...(inLibrary ? { 1: NUMBERS } : {}), ...(listed.held ? { 3: NUMBERS } : {}) }, missing: { 2: NUMBERS, ...(listed.held ? {} : { 3: NUMBERS }) },
    tally: null, heldAired: {}, onItsWay: only ? stale.onlyAsked ?? {} : listed.coming ? { 3: NUMBERS } : {}, ...stale,
  };
  client.setQueryData(["/api/v1/acquisition/followed", ""], [{ title: TITLE, status, kind: "show", ids: { tvdb: 9001 } }]);
  client.setQueryData(completenessQuery("tvdb:9001").queryKey, completeness);
  client.setQueryData(seasonsQuery("tvdb", "9001", "show").queryKey, answer as never);
  client.setQueryData(mediaSheetQuery("tvdb", "9001", "show").queryKey, { ids: { tvdb: 9001 }, owned: inLibrary, seasons: [], episodes: {} } as never);
  if (surface === "panel") {
    await import("./panel-seasons");
    const node = rendererFor("saisons")!({
      type: "saisons", follow: { title: TITLE, kind: "show", status, ids: { tvdb: 9001 } } as never, seasons,
    });
    return renderToStaticMarkup(createElement(QueryClientProvider, { client }, node));
  }
  const { SeasonList } = await import("./season-list");
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(SeasonList, {
    followed: true, followTitle: TITLE, title: TITLE,
    sheet: { ids: { tvdb: 9001 }, seasons: [], episodes: {} } as never,
    sheetInFlight: false, failed: false, ownershipKnown: true, seasons, owned: answer.owned as never, owns: inLibrary,
    missing: answer.missing as never, offCatalogue: {},
    catalog: inLibrary ? [] : seasons.map(([number, episodes]) => ({ number, episodes, airDate: "2021-01-01" })) as never,
    coming: coming ? { 3: coming } : {}, comingNumbers: answer.onItsWay, asks: asksOf(completeness, answer as never, false, { status: status ?? undefined }),
  })));
}

/** One season's row in what a surface drew. */
const rowOf = (html: string, season: number) =>
  html.split(/(?=<\w+[^>]*data-part="season")/).find((row) => new RegExp(`${i18next.t("common.season")} ${season}\\b`).test(row.replace(/<[^>]*>/g, "")))!;

const SURFACES = ["sheet", "panel"] as const;
const LINES = Object.entries(STAGES).flatMap(([name, stage]) => SURFACES.map((surface) => [name, surface, stage] as const));

describe("a season on its way", () => {
  it.each(LINES)("%s, on the %s: its step, nothing missing, no second recovery", async (_, surface, stage) => {
    const html = await drawn(surface, stage);
    const row = rowOf(html, 3).replaceAll("&#x27;", "'");

    expect(row).not.toContain("data-grab-season");
    expect(row).not.toContain('data-part="season/missing"');
    expect(row).not.toContain('data-part="season/missing-list"');
    expect(row).not.toContain('data-state="to_grab"');
    expect(row).toMatch(new RegExp(`data-part="season/standing"[^>]*>${stage.says}<`));
    const stopped = stage.card!.ladder!.some((rung) => rung.state === "blocked");
    expect(row).toContain(i18next.t(stopped ? "screens.media.seasonStopped" : "screens.media.seasonRequested"));
    // THE SEASON NOTHING BRINGS stays said, and offered.
    expect(rowOf(html, 2)).toContain("data-grab-season");
    expect(rowOf(html, 2)).toContain('data-part="season/missing"');
  });

  // FILED, PLEX ASKING: nothing went wrong, and « Arrêtée » in red said so (operator, 2027-01-01). // french-ok: the UI's word
  it.each(SURFACES)("filed, its Plex check asking somebody, the %s says it in place, calmly", async (surface) => {
    const row = rowOf(await drawn(surface, { bucket: "blocked", card: season3("verified", "blocked"), coming: false, held: 10, says: "" }), 3);

    expect(row).toMatch(new RegExp(`data-tone="neutral"[^>]*>${i18next.t("screens.media.seasonToCheck")}<`));
    expect(row).toContain(i18next.t("screens.media.seasonInPlace"));
    expect(row).not.toContain('data-tone="danger"');
  });

  // THE QUEUE, THE COUNT AND THE LIST OF ITS EPISODES ARE THREE ANSWERS, and any may be the older one: a season just
  // filed read « 0/8 · 8 manquants » and offered its recovery for six seconds, its card gone. What the server counts // french-ok: operator's screen
  // at each step of a filing, held or on its way, is `test_a_filing_says_no_gap.py`'s.
  const cards: Record<string, Stage> = {
    ...Object.fromEntries(["downloading", "sorting", "filing", "filed, checked, not counted yet"].map((name) => [name, STAGES[name]])),
    "gone from the queue": { ...STAGES.filing, card: null },
  };
  const counts = { "read while it was filed": { coming: true, held: 0 }, "read once it was indexed": { coming: false, held: 10 } };
  const ORDERS = SURFACES.flatMap((surface) => Object.entries(cards).flatMap(([card, stage]) =>
    Object.entries(counts).flatMap(([count, read]) => Object.entries(counts).map(([list, listed]) =>
      [card, count, list, surface, { ...stage, ...read, listed }] as const))));
  it.each(ORDERS)("its card %s, its count %s, its episodes %s, the %s says nothing missing and offers no recovery", async (_card, _count, _list, surface, stage) => {
    const row = rowOf(await drawn(surface, stage), 3);

    expect(row).toContain(stage.held === 10 ? "10/10" : "0/10");
    expect(row).not.toContain("data-grab-season");
    expect(row).not.toContain('data-part="season/missing"');
    expect(row).not.toContain('data-part="season/missing-list"');
    expect(row).not.toContain('data-state="to_grab"');
  });

  // FROM THE TAP: the ask is out, its card not read yet. The asks in flight are the application's, so a surface drawn
  // again meanwhile, a panel closed and opened, says it too.
  it.each(SURFACES)("just tapped, the %s says it asked and takes its act away until the card is read", async (surface) => {
    let answered = (): void => undefined;
    const ask = fly(seasonAskKey("tvdb:9001", 3), "", () => new Promise<void>((resolve) => { answered = resolve; }));
    for (const html of [await drawn(surface, null), await drawn(surface, null)]) {
      const row = rowOf(html, 3);
      expect(row).toContain(i18next.t("screens.media.seasonRequested"));
      expect(row).not.toContain("data-grab-season");
      expect(row).not.toContain('data-part="season/missing"');
      expect(rowOf(html, 2)).toContain("data-grab-season");
    }
    answered();
    await ask;
    expect(rowOf(await drawn(surface, null), 3)).toContain("data-grab-season");
  });

  it.each(SURFACES)("a show just followed, its seasons being found, the %s offers none of them", async (surface) => {
    expect(await drawn(surface, null, "verifying")).not.toContain("data-grab-season");
  });

  it.each(SURFACES)("its ask ended with nothing filed, the %s says it missing and offers it again", async (surface) => {
    const row = rowOf(await drawn(surface, null), 3);

    expect(row).toContain("data-grab-season");
    expect(row).toContain('data-part="season/missing"');
  });

  // SEARCHED IN VAIN, its request stands: « Demandée » until something comes, whatever the other seasons do, and a tap
  // searches it again. It read « 8 ép. », then « 0/8 · 8 manquants » once another season was filed (preprod, 2026-12-31). // french-ok: operator's screen
  it.each(SURFACES)("asked and searched in vain, the %s says it asked, nothing missing, and offers the search again", async (surface) => {
    const html = await drawn(surface, null, "pending", { asked: [3], onlyAsked: { 3: NUMBERS } });
    const row = rowOf(html, 3);

    expect(row).toContain(i18next.t("screens.media.seasonRequested"));
    expect(row).toContain(i18next.t("surfaces.ladder.torrentAwaited").replaceAll("'", "&#x27;"));
    expect(row).not.toContain('data-part="season/missing"');
    expect(row).toContain("data-grab-season");
    expect(rowOf(html, 2)).toContain('data-part="season/missing"');
  });

  // THREE EPISODES ASKED BY THEMSELVES, each with its card in « En cours »: the row said them missing (preprod, 2026-12-31).
  it.each(SURFACES.flatMap((surface) => [false, true].map((searching) => [surface, searching] as const)))(
    "its episodes asked by themselves, the %s says them asked, and offers the season while no search runs (runs: %s)",
    async (surface, searching) => {
      const row = rowOf(await drawn(surface, null, "pending", { onlyAsked: { 3: NUMBERS }, searching: searching ? [3] : [] }), 3);

      expect(row).toContain(i18next.t("common.onlyAsked", { count: 10 }));
      expect(row).not.toContain('data-part="season/missing"');
      expect(row.includes("data-grab-season")).toBe(!searching);
      // « CHERCHER CE QUI MANQUE » RAN FOR 34 s and no row said it: each episode is searched, none is the season's recovery. // french-ok: the UI's words
      expect(row.includes(`data-part="season/searching">${said("searched", "now")}<`)).toBe(searching);
    });

  // READ BY WHO MAY NOT SEE OTHERS, no card is served: the count alone says it comes, and a show the library holds
  // nothing of said nothing at all of its two seasons under way (dev, 2026-12-31).
  it.each(SURFACES)("a show not held, its season brought for another, the %s says it is on its way", async (surface) => {
    const stage: Stage = { bucket: "inFlight", card: null, coming: true, says: "" };
    const row = rowOf(await drawn(surface, stage, "acquiring", {}, {}, false), 3);

    expect(row).toMatch(new RegExp(`data-part="season/coming"[^>]*>${i18next.t("common.onItsWay", { count: 10 })}<`));
    expect(row).not.toContain('data-part="season/missing"');
  });

  // ITS TORRENT REMOVED IN QBITTORRENT: the row says what its card says, counts it missing and offers it again (2026-12-31).
  it.each(SURFACES)("its torrent removed, the %s says it as its card does, and offers the season", async (surface) => {
    const card = season3("downloading", "waiting");
    Object.assign(card.ladder!.find((rung) => rung.rung === "downloading")!, { download: { state: "removed", progress: 0.4, since: 2 } });
    const row = rowOf(await drawn(surface, { bucket: "inFlight", card, coming: false, says: "" }), 3);

    expect(row).toMatch(new RegExp(`data-part="season/asked"[^>]*>${i18next.t("surfaces.download.chip.removed")}<`));
    expect(row).toMatch(new RegExp(`data-part="season/standing"[^>]*>${i18next.t("surfaces.downloadCard.removed")}<`));
    expect(row).toContain('data-part="season/missing"');
    expect(row).toContain("data-grab-season");
    expect(row).not.toContain(i18next.t("screens.media.seasonRequested"));
  });

  it.each(SURFACES)("its torrent removed then asked again, the %s takes the act away at the tap", async (surface) => {
    const card = season3("downloading", "waiting");
    Object.assign(card.ladder!.find((rung) => rung.rung === "downloading")!, { download: { state: "removed", progress: 0.4 } });
    let answered = (): void => undefined;
    const ask = fly(seasonAskKey("tvdb:9001", 3), "", () => new Promise<void>((resolve) => { answered = resolve; }));
    const row = rowOf(await drawn(surface, { bucket: "inFlight", card, coming: false, says: "" }), 3);
    answered();
    await ask;

    expect(row).toContain(i18next.t("screens.media.seasonRequested"));
    expect(row).not.toContain("data-grab-season");
  });

  // THE COUNT READ AGAIN BEFORE THE SEASONS, after each search: « 16 en cours » of what was only asked, for 1 to 4 s.
  it.each(SURFACES)("the seasons read older than the count, the %s says them asked", async (surface) => {
    const row = rowOf(await drawn(surface, null, "pending", { onlyAsked: { 3: NUMBERS } }, {}), 3);

    expect(row).toContain(i18next.t("common.onlyAsked", { count: 10 }));
    expect(row).not.toContain(i18next.t("common.onItsWay", { count: 10 }));
  });

  // SEARCHED IN VAIN, what its follow looks for by itself is missing, and stays so while it is searched again.
  it.each(SURFACES)("its follow searching it again by itself, the %s says it missing and offers nothing meanwhile", async (surface) => {
    const card = { ...STAGES.searching.card!, trigger: "automatic" as const };
    const row = rowOf(await drawn(surface, { ...STAGES.searching, card }, "pending", { asked: [], searching: [3] }), 3);

    expect(row).toContain('data-part="season/missing"');
    expect(row).not.toContain("data-grab-season");
    expect(row).toContain(`data-part="season/searching">${said("searched", "now")}<`);
  });

  // THE RELEASE OF A SEASON ITS FOLLOW ASKED IS TAKEN: the queue, the count and the seasons read are three answers, and
  // the row went without a word while the seasons said it taken and the queue still searched (preprod, 2026-12-31).
  const taking = { "still searched": STAGES.searching, "downloading": STAGES.downloading };
  const asksRead = { "still asked": { asked: [3], onlyAsked: { 3: NUMBERS } }, "taken": { asked: [], onItsWay: { 3: NUMBERS } } };
  const TAKES = SURFACES.flatMap((surface) => Object.entries(taking).flatMap(([card, stage]) =>
    [true, false].flatMap((counted) => Object.entries(asksRead).map(([list, stale]) =>
      [card, counted ? "taken" : "still asked", list, surface, stage, stale] as const))));
  it.each(TAKES)("its card %s, its count %s, its seasons %s: the %s keeps one mark", async (_card, count, _list, surface, stage, stale) => {
    const card = { ...stage.card!, trigger: "automatic" as const };
    const asks = count === "taken" ? {} : { onlyAsked: { 3: NUMBERS } };
    const row = rowOf(await drawn(surface, { ...stage, card, coming: count === "taken" }, "acquiring", asks, stale), 3);

    expect(row).toContain(`>${i18next.t("screens.media.seasonRequested")}<`);
    expect(row).toMatch(new RegExp(`data-part="season/standing"[^>]*>${stage.says}<`));
    for (const other of ["coming", "missing"]) expect(row).not.toContain(`data-part="season/${other}"`);
  });

  // ONE EPISODE COPIED, FOUR ASKED AGAIN: the head said « 1 en cours · 4 demandés » and the row « Demandée » alone. // french-ok: operator's screen
  const waiting = { bucket: "inFlight" as const, coming: false, says: "", held: 5, brings: 5 };
  const asked4 = { asked: [3], onlyAsked: { 3: [7, 8, 9, 10] } };
  it.each(SURFACES.flatMap((surface) => [["waits for a search", null], ["is queued", { ...STAGES.searching.card!, searchQueued: true }], ["is searched", STAGES.searching.card], ["is stopped", STAGES["stopped at the filing"].card]]
    .map(([how, card]) => [surface, how as string, card as QueueCard | null] as const)))("one episode comes and four are asked, the %s says both once while the season %s", async (surface, how, card) => {
    const row = rowOf(await drawn(surface, { ...waiting, card }, "pending", asked4), 3);
    const figures = `${i18next.t("common.onItsWay", { count: 1 })} · ${i18next.t("common.onlyAsked", { count: 4 })}`;

    expect(row.split(`>${figures}<`)).toHaveLength(2);
    expect(row).toContain(how === "is queued" ? `>${i18next.t("screens.media.seasonQueued")}<` : 'data-part="season/standing"');
    expect(row).not.toContain(`>${i18next.t("screens.media.seasonRequested")}<`);
    expect(row.includes(`>${i18next.t("screens.media.seasonStopped")}<`)).toBe(how === "is stopped");
    expect(row).not.toContain('data-part="season/missing"');
  });

  // THE REST ASKED AN INSTANT AGO, its card read before the count: « Demandée » then « En file » for half a second, the one that comes dropped. // french-ok: operator's screen
  it.each(SURFACES.flatMap((surface) => [["is searched", STAGES.searching.card], ["is queued", { ...STAGES.searching.card!, searchQueued: true }]]
    .map(([how, card]) => [surface, how as string, card as QueueCard] as const)))("one episode comes and the rest was just asked, the %s says both while the season %s", async (surface, _how, card) => {
    const row = rowOf(await drawn(surface, { ...waiting, brings: 1, card }), 3);

    expect(row).toContain(`>${i18next.t("common.onItsWay", { count: 1 })} · ${i18next.t("common.onlyAsked", { count: 4 })}<`);
    expect(row).not.toContain(`>${i18next.t("screens.media.seasonRequested")}<`);
    expect(row).not.toContain('data-part="season/missing"');
  });

  it.each(SURFACES)("the season whole under one recovery, the %s says no figure beside it", async (surface) => {
    const row = rowOf(await drawn(surface, { ...waiting, card: null, held: 0, brings: 10 }, "pending", { asked: [3], onlyAsked: { 3: NUMBERS } }), 3);

    expect(row).toContain(`>${i18next.t("screens.media.seasonRequested")}<`);
    expect(row).not.toContain(i18next.t("common.onlyAsked", { count: 10 }));
  });

  // FILED AND COUNTED, it still owes its Plex check, as its card in « En cours » says: the row said « 10/10 » alone for 38 s.
  it.each(SURFACES)("filed and counted, the %s says its check in Plex", async (surface) => {
    const row = rowOf(await drawn(surface, { ...STAGES["filed, checked, not counted yet"], coming: false, held: 10 }), 3);

    expect(row).toContain("10/10");
    expect(row).toMatch(new RegExp(`data-part="season/standing"[^>]*>${said("verified", "now")}<`));
    expect(row).not.toContain("data-grab-season");
    expect(row).not.toContain('data-part="season/missing"');
  });
});
