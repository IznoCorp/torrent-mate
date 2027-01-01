// A closed tunnel's card in « À traiter » carries « Marquer comme vu » as a labelled act (row 836, L8).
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

/** A closed tunnel's card, with an identity behind it or none. */
function closed(title: string, journeyId: string | null, ids: Record<string, number> | null): QueueCard {
  return {
    title, kind: "movie", ids, poster: null, season: null, episode: null, journeyId, acquisitionId: `a-${journeyId}`,
    closure: { reason: "returned", winner: null }, ladder: [{ rung: "verified", state: "done", reason: null, at: null }],
  } as unknown as QueueCard;
}

/** The acts a card asks: their labels and the journey « Marquer comme vu » carries. */
async function actsOf(card: QueueCard): Promise<{ labels: string[]; seenJourney: string | null }> {
  const acts = [...(await todoActsMarkup([card])).matchAll(/<button([^>]*)>([^<]*)</g)];
  const seen = acts.find(([, attributes]) => attributes.includes("data-closure-seen="));
  return {
    labels: acts.map(([, , label]) => label.trim()),
    seenJourney: seen ? /data-journey-id="([^"]*)"/.exec(seen[1])?.[1] ?? null : null,
  };
}

describe("a closed tunnel's card in « À traiter »", () => {
  beforeAll(async () => {
    await i18next.changeLanguage("fr");
  });

  it("carries « Marquer comme vu » alone, by its own journey", async () => {
    expect(await actsOf(closed("An Invented Film", "tunnel-1", { tmdb: 11 }))).toEqual({ labels: [i18next.t("panels.journey.markSeen")], seenJourney: "tunnel-1" });
    expect(await actsOf(closed("Another Invented Film", "tunnel-2", null))).toEqual({ labels: [i18next.t("panels.journey.markSeen")], seenJourney: "tunnel-2" });
  });

  it("keeps « Voir la fiche » on a closed card no journey serves", async () => {
    expect(await actsOf(closed("A Third Invented Film", null, { tmdb: 13 }))).toEqual({ labels: [i18next.t("panels.journey.seeSheet")], seenJourney: null });
  });
});
