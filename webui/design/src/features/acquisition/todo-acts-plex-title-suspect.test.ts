// A title-suspect Plex card offers « Confirmer » alone, and says why.
//
// WHAT MAKES THIS NON-VACUOUS. Plex's item holds the identifier the library holds, under another title: the
// block's cause was not served, so the card read « Plex l'a reconnu comme … pas comme ce titre » and offered
// « Corriger », which re-matches Plex on the identifier it already has and changes nothing. The tab is drawn
// over such a card beside a real mismatch: the first has one act and its own sentence, the second keeps both.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import { todoActsMarkup } from "./acts-markup.test-support";

const held = vi.hoisted(() => ({ blocked: [] as unknown[] }));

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
      data: { takeable: [], inFlight: [], blocked: held.blocked, arrivals: [] }, isError: false,
    }),
  };
});
vi.mock("./resumed", () => ({ useResumedMessage: () => undefined }));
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

/** A card blocked on Plex's match: the right identifier under another title, or another identifier. */
function card(episode: number, titleSuspect: boolean): QueueCard {
  return {
    title: TITLE, kind: "show", ids: { tvdb: 371980 }, poster: null, season: 2, episode,
    journeyId: `tunnel-${episode}`, acquisitionId: `wanted-${episode}`, mediaId: `media-${episode}`,
    plexMatch: { title: "Severance (2022)", ids: { tvdb: 371980 }, ...(titleSuspect ? { titleSuspect: true } : {}) },
    ladder: [{ rung: "verified", state: "blocked", reason: "plex", at: null }],
  } as unknown as QueueCard;
}

/**
 * The journey every element carrying one verb carries in the drawn tab.
 *
 * @param markup The tab's markup.
 * @param verb The act's attribute, without `data-`.
 * @returns For each element carrying the verb, its `data-journey-id`, or `missing` when it has none.
 */
function carriedBy(markup: string, verb: string): string[] {
  return [...markup.matchAll(/<[a-z]+\b([^>]*)>/g)]
    .map(([, attributes]) => attributes)
    .filter((attributes) => attributes.includes(` data-${verb}="`))
    .map((attributes) => /data-journey-id="([^"]*)"/.exec(attributes)?.[1] ?? "missing");
}


/** The tab drawn over these blocked cards. */
async function drawn(cards: QueueCard[]): Promise<string> {
  held.blocked = cards;
  const { TodoTab } = await import("./todo-tab");
  await i18next.changeLanguage("fr");
  return (renderToStaticMarkup(createElement(TodoTab)) + await todoActsMarkup(cards)).replace(/&#x27;/g, "'");
}

describe("a Plex card whose match holds the right identifier under another title", () => {
  it("offers « Confirmer » alone: a correction would change nothing", async () => {
    const markup = await drawn([card(1, true)]);
    expect(carriedBy(markup, "plex-confirm")).toEqual(["tunnel-1"]);
    expect(carriedBy(markup, "plex-correct")).toEqual([]);
  });

  it("says Plex holds the right identifier under another title", async () => {
    const markup = await drawn([card(1, true)]);
    expect(markup).toContain(i18next.t("surfaces.card.plexTitleSuspect", { title: "Severance (2022)" }));
    expect(markup).not.toContain(i18next.t("surfaces.card.plexMatch", { title: "Severance (2022)" }));
  });

  it("keeps « Corriger » on a match that names another identifier", async () => {
    const markup = await drawn([card(2, false)]);
    expect(carriedBy(markup, "plex-confirm")).toEqual(["tunnel-2"]);
    expect(carriedBy(markup, "plex-correct")).toEqual(["tunnel-2"]);
    // PLEX MAY HAVE READ THE FOLDER SINCE: the check is run again from the card itself.
    expect(carriedBy(markup, "journey-requeue")).toEqual(["tunnel-2"]);
  });
});
