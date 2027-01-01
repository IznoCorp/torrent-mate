// « À traiter »'s acts on a card's folder carry that card's own staged medium (row 106): « Abandonner »
// on a step in error, « Résoudre » on a card to resolve and on one set aside, « Supprimer » on one set
// aside — each the `mediaId` the server served for its card, an empty value where it served none.
//
// WHAT MAKES THIS NON-VACUOUS. The tab is rendered, not its helpers, over two cards of one title whose
// ids differ from each other and from the title: a act carrying the title, the other card's id, or
// nothing at all is read in what is drawn.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import { todoActsMarkup } from "./acts-markup.test-support";

// What the queue's read serves: the blocked cards, the arrivals (where a card set aside stands).
const held = vi.hoisted(() => ({ blocked: [] as unknown[], arrivals: [] as unknown[] }));

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/engine-drawing", () => ({
  useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }),
  posterArtwork: () => ({ source: undefined, icon: "", label: "?" }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }) },
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
  heldRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));
vi.mock("../../lib/queue", async (original) => {
  const real = await original<typeof import("../../lib/queue")>();
  return {
    STAGED_MEDIUM: real.STAGED_MEDIUM,
    carriedMedium: real.carriedMedium,
    queueKey: (scenario: string) => ["queue", scenario],
    queueNow: () => ({ takeable: [], blocked: [], stuck: [] }),
    useStaging: () => ({ data: { stuck: [], moving: [], settled: [] } }),
    useAcquisitionQueue: () => ({
      data: { takeable: [], inFlight: [], blocked: held.blocked, arrivals: held.arrivals }, isError: false,
    }),
  };
});
vi.mock("./resumed", () => ({ useResumedMessage: () => undefined }));
// THE PIPELINE'S STATUS IS NOT READ HERE: the automatic trigger is taken as on (row 403).
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useTriggerOff: () => null,
  useGrabNextSearch: () => ({ data: undefined }),
}));
vi.mock("./todo-pills", () => ({
  TODO_SEARCH_KEY: "todoSearch", TodoPills: () => null,
  todoFilterInForce: () => "all", todoSortInForce: () => "urgency",
}));

const TITLE = "Severance";

/** A card of the series, as the server serves it, stopped on a rung. */
function card(episode: number, mediaId: string | null, fields: Record<string, unknown>): QueueCard {
  return {
    title: TITLE, kind: "show", ids: { tvdb: 371980 }, poster: null, season: 2, episode,
    journeyId: `tunnel-${episode}`, acquisitionId: `wanted-${episode}`, mediaId, ...fields,
  } as unknown as QueueCard;
}

const STOPPED = { ladder: [{ rung: "scraped", state: "blocked", reason: "no_match", at: null }] };
const FAILED = { failedStep: "scrape", ladder: [{ rung: "scraped", state: "blocked", reason: "step_error", at: null }] };
const STRAY = { ...FAILED, failedReason: { code: "step.not_a_medium", params: { name: TITLE, directory: "098-AUTRES" } } };
/** What draws « Choisir » in place of « Relancer ». */
const AUDIO = { code: "step.verify.audio_missing", params: { accepted: ["fr"], found: ["en"] } };
const ASIDE = { ladder: [{ rung: "sorted", state: "aside", reason: null, at: null }] };

/**
 * The staged medium every act of one verb carries in the drawn tab, in the order the acts are drawn.
 *
 * @param markup The tab's markup.
 * @param verb The act's attribute, without `data-`.
 * @returns For each element carrying the verb, its `data-staged-medium`, or `missing` when it has none.
 */
function carriedBy(markup: string, verb: string): string[] {
  return [...markup.matchAll(/<[a-z]+\b([^>]*)>/g)]
    .map(([, attributes]) => attributes)
    .filter((attributes) => attributes.includes(` data-${verb}="`))
    .map((attributes) => /data-staged-medium="([^"]*)"/.exec(attributes)?.[1] ?? "missing");
}

/** The tab drawn over the cards held, in French. */
async function drawnTab(): Promise<string> {
  const { TodoTab } = await import("./todo-tab");
  await i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(TodoTab)) + await todoActsMarkup(held.blocked, held.arrivals);
}

describe("the acts « À traiter » draws on a card's folder", () => {
  let markup = "";

  beforeAll(async () => {
    held.blocked = [
      card(4, "aaaaaaaaaaaaaaaa", FAILED),
      card(5, null, FAILED),
      card(6, "bbbbbbbbbbbbbbbb", STOPPED),
      card(7, null, STOPPED),
    ];
    held.arrivals = [card(8, "cccccccccccccccc", ASIDE), card(9, null, ASIDE)];
    markup = await drawnTab();
  });

  it("abandon each card in error's own staged medium, and offer nothing where there is no folder to set aside", () => {
    expect(carriedBy(markup, "journey-abandon")).toEqual(["aaaaaaaaaaaaaaaa"]);
  });

  it("are offered on the earlier journey of a folder a later one uses, each act naming its own journey", async () => {
    const before = [held.blocked, held.arrivals];
    held.blocked = [{ ...card(4, null, { ...FAILED, failedReason: AUDIO }), removalMediaId: "bbbbbbbbbbbbbbbb" }, card(5, "bbbbbbbbbbbbbbbb", FAILED)];
    held.arrivals = [{ ...card(8, null, ASIDE), removalMediaId: "bbbbbbbbbbbbbbbb" }];
    const drawn = await drawnTab();
    [held.blocked, held.arrivals] = before;
    const named = (verb: string) => [...drawn.matchAll(new RegExp(`<[a-z]+\\b[^>]*data-${verb}="[^>]*>`, "g"))]
      .map(([tag]) => /data-journey-id="([^"]*)"/.exec(tag)?.[1]);
    expect(carriedBy(drawn, "journey-abandon")).toEqual(["bbbbbbbbbbbbbbbb", "bbbbbbbbbbbbbbbb"]);
    expect(named("journey-abandon")).toEqual(["tunnel-4", "tunnel-5"]);
    expect([carriedBy(drawn, "staging-delete"), named("staging-delete")]).toEqual([["bbbbbbbbbbbbbbbb"], ["tunnel-8"]]);
  });

  it("end the journey alone of what is neither a film nor a show, whose folder stays where it is", async () => {
    const before = held.blocked;
    held.blocked = [card(4, "aaaaaaaaaaaaaaaa", { ...STRAY, acquisitionId: null }), card(5, "bbbbbbbbbbbbbbbb", STRAY)];
    const drawn = await drawnTab();
    held.blocked = before;
    // A RELEASE A REQUEST BROUGHT is set aside with its folder; what nobody asked for is only told.
    expect(carriedBy(drawn, "journey-abandon")).toEqual(["bbbbbbbbbbbbbbbb"]);
    expect([...drawn.matchAll(/data-lost-abandon="/g)]).toHaveLength(1);
    expect(/<[a-z]+\b[^>]*data-lost-abandon="[^>]*>/.exec(drawn)?.[0]).toContain('data-journey-id="tunnel-4"');
  });

  it("resolve each card's own staged medium, the cards set aside's included", () => {
    expect(carriedBy(markup, "resolution")).toEqual(["bbbbbbbbbbbbbbbb", "", "cccccccccccccccc", ""]);
  });

  it("delete each card set aside's own staged medium, none where it serves none", () => {
    expect(carriedBy(markup, "staging-delete")).toEqual(["cccccccccccccccc", ""]);
  });
});
