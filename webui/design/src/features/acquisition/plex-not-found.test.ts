// The not-found block: a folder Plex shows no item for says so, names the title it searched, and offers
// « Corriger » and « Revérifier » — never « Confirmer », nor any other door to a confirmation — on its
// card, in its panel and on the resolution screen.
//
// WHAT MAKES THIS NON-VACUOUS. The surfaces are rendered, not their helpers: the confirmation was
// offered by four attributes (`data-plex-confirm`, the panel's `plex-confirm`, « Laisser tel quel »
// and a candidate's « Choisir »), and each is looked for in what is drawn.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import { primaryAction, secondaryActions } from "./follow-actions";
import { followFacts, type FollowFacts } from "./follow-facts";
import { mediumCardMarkup } from "./card-markup";

const FOLDER = "Star Trek: Strange New Worlds (2022)";
const HELD = "Star Trek: Strange New Worlds";

const held = vi.hoisted(() => ({ cards: [] as unknown[] }));

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: () => "" }),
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
}));
vi.mock("../../lib/queue", () => ({
  queueKey: (scenario: string) => ["queue", scenario],
  queueNow: () => ({ takeable: [], blocked: [], stuck: [] }),
  useStaging: () => ({ data: { stuck: [], moving: [], settled: held.cards } }),
  useAcquisitionQueue: () => ({ data: { takeable: [], inFlight: [], blocked: held.cards, arrivals: [] }, isError: false }),
}));
vi.mock("./decision-queries", () => ({ useDecisions: () => ({ data: { pending: [], settled: [] } }) }));
vi.mock("./resumed", () => ({ useResumedMessage: () => undefined }));
vi.mock("./todo-pills", () => ({
  TODO_SEARCH_KEY: "todoSearch", TodoPills: () => null,
  todoFilterInForce: () => "all", todoSortInForce: () => "urgency",
}));
vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ folder: FOLDER }) }));

/** The settled folder's card, blocked on a Plex check that found no item — as the server serves it. */
const card = {
  title: FOLDER, kind: "show", ids: { tvdb: 382389 }, poster: null, journeyId: "tunnel-1", acquisitionId: "wanted-1",
  ladder: [{ rung: "verified", state: "blocked", reason: "plex_match", at: null }],
  plexMatch: { title: HELD, found: false, ids: null },
} as unknown as QueueCard;

/** What one component draws over the card held, in French. */
async function drawn(load: () => Promise<() => unknown>): Promise<string> {
  const Component = (await load()) as () => null;
  held.cards = [card];
  await i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(Component));
}

/** The visible words of a markup. */
const wordsOf = (markup: string) => markup.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");

describe("the card of a folder Plex shows no item for", () => {
  it("says nothing was found, names the title searched, and never says « à confirmer »", async () => {
    await i18next.changeLanguage("fr");
    const words = wordsOf(mediumCardMarkup(card));
    expect(words).toContain(`Plex ne montre aucun élément pour ce dossier. Titre cherché : « ${HELD} ».`); // french-ok: the rendered copy the test asserts, fr.json's words
    expect(words).toContain("vérifié dans Plex — introuvable"); // french-ok: the rendered copy the test asserts, fr.json's words
    expect(words).not.toContain("à confirmer"); // french-ok: the rendered copy the test asserts, fr.json's words
    expect(words).not.toContain("reconnu");
  });

  it("offers « Corriger » and « Revérifier » at its foot in « À traiter », never « Confirmer »", async () => {
    const markup = await drawn(async () => (await import("./todo-tab")).TodoTab);
    expect(markup).toContain(`data-plex-correct="${FOLDER}"`);
    expect(markup).toContain(`data-journey-requeue="${FOLDER}"`);
    expect(markup).not.toContain("data-plex-confirm");
    expect(wordsOf(markup)).toContain("Revérifier"); // french-ok: the rendered copy the test asserts, fr.json's words
    expect(wordsOf(markup)).not.toContain("Confirmer"); // french-ok: the rendered copy the test asserts, fr.json's words
  });

  it("never says « vérifié dans Plex » alone on its panel's chip", async () => {
    await i18next.changeLanguage("fr");
    const queue = { takeable: [], inFlight: [], blocked: [card], arrivals: [] };
    // The follows and the incomplete shows empty, the medium held by no library.
    const facts = followFacts(FOLDER, {
      held: <Result,>(key: readonly unknown[]) => (key[0] === "queue" ? queue
        : JSON.stringify(key).includes("membership") ? { inLibrary: false } : []) as Result,
    });
    expect(facts?.stage).toBe("vérifié dans Plex — introuvable"); // french-ok: the rendered copy the test asserts, fr.json's words
  });

  it("offers the same two acts in its panel", () => {
    const facts = {
      follow: { title: FOLDER, kind: "show", status: "up_to_date", ids: card.ids },
      plexMatch: true, plexNotFound: true, tunnelError: false, closure: null, setAside: false,
      toResolve: false, toTake: false, incomplete: false, isFollowed: false, inLibrary: false,
      hasSheet: true, followOffer: null, journey: FOLDER,
    } as unknown as FollowFacts;
    const verbs = [primaryAction(facts), ...secondaryActions(facts)]
      .flatMap((act) => Object.keys(act?.target ?? {}));
    expect(verbs).toContain("plex-correct");
    expect(verbs).toContain("journey-requeue");
    expect(verbs).not.toContain("plex-confirm");
  });
});

describe("the resolution screen of a folder Plex shows no item for", () => {
  const screen = () => drawn(async () => (await import("./resolution-screen")).ResolutionScreen);

  it("says nothing was found and shows the title searched, its identity beside it", async () => {
    const words = wordsOf(await screen());
    expect(words).toContain("Plex ne montre aucun élément pour ce dossier : il n&#x27;y a rien à confirmer."); // french-ok: the rendered copy the test asserts, fr.json's words
    expect(words).toContain(HELD);
    expect(words).toContain("Titre cherché · TVDB 382389"); // french-ok: the rendered copy the test asserts, fr.json's words
  });

  it("offers « Corriger » and « Revérifier », and no door to a confirmation or another identity", async () => {
    const markup = await screen();
    expect(markup).toContain(`data-plex-correct="${FOLDER}"`);
    expect(markup).toContain(`data-journey-requeue="${FOLDER}"`);
    for (const door of ["data-plex-confirm", "data-leave", "data-resolve=", "data-manual", "data-not-media"]) {
      expect(markup, door).not.toContain(door);
    }
  });
});
