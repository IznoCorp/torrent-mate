// The Plex answers « À traiter » draws carry the card's own journey and are not offered without one (served-state P1).
//
// WHAT MAKES THIS NON-VACUOUS. `todo-acts-journey-id.test.ts` renders the relaunch of a failed step only. The tab is
// rendered here over Plex cards — one where Plex found nothing, one holding a match to confirm — each with a
// journey of its own, and over the same cards with none: a act carrying the title or another card's journey is
// read in the markup, and a act drawn for a card no tunnel carries yet is counted.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, describe, expect, it, vi } from "vitest";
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

/** A card whose Plex check ended as *found* says, with the journey the server served for it (or none). */
function card(episode: number, journeyId: string | null, found: boolean): QueueCard {
  return {
    title: TITLE, kind: "show", ids: { tvdb: 371980 }, poster: null, season: 2, episode,
    journeyId, acquisitionId: `wanted-${episode}`, mediaId: `media-${episode}`,
    plexMatch: found ? { title: "Other", year: 2022 } : { title: TITLE, found: false },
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
  return renderToStaticMarkup(createElement(TodoTab)) + await todoActsMarkup(cards);
}

describe("the Plex acts of a card where Plex found nothing", () => {
  it("carry the card's own journey: « Corriger », « Revérifier » and « Abandonner »", async () => {
    const markup = await drawn([card(1, "tunnel-1", false)]);
    expect(carriedBy(markup, "plex-correct")).toEqual(["tunnel-1"]);
    expect(carriedBy(markup, "journey-requeue")).toEqual(["tunnel-1"]);
    expect(carriedBy(markup, "plex-abandon")).toEqual(["tunnel-1"]);
  });

  it("are not offered on a card no tunnel carries yet", async () => {
    const markup = await drawn([card(1, null, false)]);
    expect(carriedBy(markup, "plex-correct")).toEqual([]);
    expect(carriedBy(markup, "journey-requeue")).toEqual([]);
    expect(carriedBy(markup, "plex-abandon")).toEqual([]);
  });
});

describe("the Plex acts of a card holding a match to confirm", () => {
  it("carry the card's own journey: « Confirmer » and « Corriger »", async () => {
    const markup = await drawn([card(1, "tunnel-1", true), card(2, "tunnel-2", true)]);
    expect(carriedBy(markup, "plex-confirm").sort()).toEqual(["tunnel-1", "tunnel-2"]);
    expect(carriedBy(markup, "plex-correct").sort()).toEqual(["tunnel-1", "tunnel-2"]);
  });

  it("are not offered on a card no tunnel carries yet", async () => {
    const markup = await drawn([card(1, "tunnel-1", true), card(2, null, true)]);
    expect(carriedBy(markup, "plex-confirm")).toEqual(["tunnel-1"]);
    expect(carriedBy(markup, "plex-correct")).toEqual(["tunnel-1"]);
  });
});
