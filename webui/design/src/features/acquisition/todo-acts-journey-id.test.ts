// « À traiter »'s acts on a tunnel carry that card's own journey (served-state P1): « Relancer », and the
// three Plex answers — each the `journeyId` the server served for its card, and not offered where it served none.
//
// WHAT MAKES THIS NON-VACUOUS. The tab is rendered, not its helpers, over cards of one title whose
// journeys differ from each other and from the title: a act carrying the title, the other card's journey
// or nothing is read in what is drawn, and a card with no tunnel yet draws no such act.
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

/** A card of the series stopped on a step that failed, as the server serves it. */
function card(episode: number, journeyId: string | null): QueueCard {
  return {
    title: TITLE, kind: "show", ids: { tvdb: 371980 }, poster: null, season: 2, episode,
    journeyId, acquisitionId: `wanted-${episode}`, mediaId: `media-${episode}`, failedStep: "scrape",
    ladder: [{ rung: "scraped", state: "blocked", reason: "step_error", at: null }],
  } as unknown as QueueCard;
}

/**
 * The journey every act of one verb carries in the drawn tab, in the order the acts are drawn.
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

describe("the « Relancer » act « À traiter » draws on a failed step", () => {
  let markup = "";

  beforeAll(async () => {
    held.blocked = [card(6, "tunnel-6"), card(7, "tunnel-7"), card(8, null)];
    const { TodoTab } = await import("./todo-tab");
    await i18next.changeLanguage("fr");
    markup = renderToStaticMarkup(createElement(TodoTab)) + await todoActsMarkup(held.blocked);
  });

  it("carries each card's own journey, in the order the cards are drawn", () => {
    expect(carriedBy(markup, "journey-requeue").sort()).toEqual(["tunnel-6", "tunnel-7"]);
  });

  it("is not offered on the card no tunnel carries yet", () => {
    expect(carriedBy(markup, "journey-requeue")).toHaveLength(2);
    expect(carriedBy(markup, "journey-abandon")).toHaveLength(3);
  });
});

describe("the act of a film no source dates", () => {
  it("opens the journey its year is typed in, in place of « Relancer »", async () => {
    held.blocked = [{
      ...card(6, "tunnel-6"), kind: "movie", failedStep: "verify",
      failedReason: { code: "step.verify.blocked", params: { name: TITLE, checks: ["nfo_valid"], missing: "year" } },
    }];
    const { TodoTab } = await import("./todo-tab");
    await i18next.changeLanguage("fr");
    const markup = renderToStaticMarkup(createElement(TodoTab)) + await todoActsMarkup(held.blocked);

    expect(markup).toContain('data-journey="wanted-6"');
    expect(markup).toContain(i18next.t("screens.acquisition.todoYearFoot"));
    expect(markup).not.toContain("data-journey-requeue");
  });
});

describe("the act of a medium without the audio asked", () => {
  it("opens the journey the choice is made in, in place of « Relancer »", async () => {
    held.blocked = [{
      ...card(6, "tunnel-6"), failedStep: "verify",
      failedReason: { code: "step.verify.audio_missing", params: { name: TITLE, release: TITLE, accepted: ["VF"], found: ["en"], episodes: [] } },
    }];
    const { TodoTab } = await import("./todo-tab");
    await i18next.changeLanguage("fr");
    const markup = renderToStaticMarkup(createElement(TodoTab)) + await todoActsMarkup(held.blocked);

    expect(markup).toContain('data-journey="wanted-6"');
    expect(markup).toContain(i18next.t("screens.acquisition.todoAudioFoot"));
    expect(markup).not.toContain("data-journey-requeue");
  });
});
