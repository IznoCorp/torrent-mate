// A closed tunnel's card in « À traiter » carries « Marquer comme vu » as a labelled foot (row 836, L8).
//
// WHAT MAKES THIS NON-VACUOUS. The tab counts every closed card while the act that takes one out of the count
// stood in its panel alone. The tab is rendered over two closed cards, one with a sheet behind it and one with
// none: each must carry « Marquer comme vu » alone, addressed by its own journey, and no « × »; a card no journey
// serves keeps « Voir la fiche ».
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";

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

/** A closed tunnel's card, with an identity behind it or none. */
function closed(title: string, journeyId: string | null, ids: Record<string, number> | null): QueueCard {
  return {
    title, kind: "movie", ids, poster: null, season: null, episode: null, journeyId, acquisitionId: `a-${journeyId}`,
    closure: { reason: "returned", winner: null }, ladder: [{ rung: "verified", state: "done", reason: null, at: null }],
  } as unknown as QueueCard;
}

/** The feet each card draws, by its title: their labels and the journey « Marquer comme vu » carries. */
function feetOf(markup: string, title: string): { labels: string[]; seenJourney: string | null } {
  const at = markup.indexOf(`>${title}<`);
  const card = markup.slice(markup.lastIndexOf('data-part="card"', at), markup.indexOf('data-part="card"', at + 1) >>> 0);
  const feet = [...card.matchAll(/<(?:button|a)([^>]*data-part="card\/foot"[^>]*)>([^<]*)</g)];
  const seen = feet.find(([, attributes]) => attributes.includes("data-closure-seen="));
  return {
    labels: feet.map(([, , label]) => label.trim()),
    seenJourney: seen ? /data-journey-id="([^"]*)"/.exec(seen[1])?.[1] ?? null : null,
  };
}

describe("a closed tunnel's card in « À traiter »", () => {
  let markup = "";

  beforeAll(async () => {
    held.blocked = [closed("An Invented Film", "tunnel-1", { tmdb: 11 }), closed("Another Invented Film", "tunnel-2", null), closed("A Third Invented Film", null, { tmdb: 13 })];
    const { TodoTab } = await import("./todo-tab");
    await i18next.changeLanguage("fr");
    markup = renderToStaticMarkup(createElement(TodoTab));
  });

  it("carries « Marquer comme vu » alone, by its own journey", () => {
    expect(feetOf(markup, "An Invented Film")).toEqual({ labels: [i18next.t("panels.journey.markSeen")], seenJourney: "tunnel-1" });
    expect(feetOf(markup, "Another Invented Film")).toEqual({ labels: [i18next.t("panels.journey.markSeen")], seenJourney: "tunnel-2" });
  });

  it("keeps « Voir la fiche » on a closed card no journey serves", () => {
    expect(feetOf(markup, "A Third Invented Film")).toEqual({ labels: [i18next.t("panels.journey.seeSheet")], seenJourney: null });
  });
});
