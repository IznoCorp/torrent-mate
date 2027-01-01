// The not-found block: a folder Plex shows no item for says so, names the title it searched, and offers
// « Corriger » and « Revérifier » — never « Confirmer », nor any other door to a confirmation — on its
// card, in its panel and on the resolution screen.
//
// WHAT MAKES THIS NON-VACUOUS. The surfaces are rendered, not their helpers: the confirmation was
// offered by four attributes (`data-plex-confirm`, the panel's `plex-confirm`, « Laisser tel quel »
// and a candidate's « Choisir »), and each is looked for in what is drawn.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import { todoActsMarkup } from "./acts-markup.test-support";
import { primaryAction, secondaryActions } from "./follow-actions";
import { followFacts, type FollowFacts } from "./follow-facts";
import { mediumCardMarkup } from "./card-markup";
import { producerFor } from "../../ui/panel/contract";
import "./panel-follow";
import { rightsOf, type Right, type Rights } from "../../lib/rights";
import type { Schemas } from "../../lib/contract-schemas";

const FOLDER = "Star Trek: Strange New Worlds (2022)";
const HELD = "Star Trek: Strange New Worlds";

// What the mocks serve, set by each case: the cards, the account's rights (null: every right), and the
// decisions waiting.
const held = vi.hoisted(() => ({ cards: [] as unknown[], rights: null as unknown, pending: [] as unknown[] }));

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
  useRights: () => held.rights ?? ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
  heldRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));
vi.mock("../../lib/queue", () => ({
  heldCardWhere: (_held: unknown, which: (one: QueueCard) => boolean) => (held.cards as QueueCard[]).find(which),
  queueKey: (scenario: string) => ["queue", scenario],
  queueNow: () => ({ takeable: [], blocked: [], stuck: [] }),
  useStaging: () => ({ data: { stuck: [], moving: [], settled: held.cards } }),
  useAcquisitionQueue: () => ({ data: { takeable: [], inFlight: [], blocked: held.cards, arrivals: [] }, isError: false }),
}));
// The identity the reads already hold of the folder, which gives the panel its sheet.
vi.mock("../../lib/held-identity", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/held-identity")>()),
  heldIdentity: () => ({ ids: { tvdb: 382389 } }),
}));
vi.mock("./decision-queries", () => ({ useDecisions: () => ({ data: { pending: held.pending, settled: [] } }) }));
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
vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ folder: FOLDER }), useSearch: () => ({ journey: "tunnel-1" }) }));

/** The settled folder's card, blocked on a Plex check that found no item — as the server serves it. */
const card = {
  title: FOLDER, kind: "show", ids: { tvdb: 382389 }, poster: null, journeyId: "tunnel-1", acquisitionId: "wanted-1",
  ladder: [{ rung: "verified", state: "blocked", reason: "plex_match", at: null }],
  plexMatch: { title: HELD, found: false, ids: null },
} as unknown as QueueCard;

/** The same card where Plex DID find an item, another one than held: a match to confirm or correct. */
const disagreeing = {
  ...card, plexMatch: { title: "Star Trek: Discovery", found: true, ids: { tvdb: 328711 } },
} as unknown as QueueCard;

/** The same card where Plex lists the item and matched it to nothing (dev replay, 2026-12-28). */
const unrecognised = { ...card, plexMatch: { title: HELD, recognised: false, ids: null } } as unknown as QueueCard;

/** The same card, filed under a folder no section of Plex covers (dev replay, 2026-12-28, D3). */
const sectionless = { ...card, plexMatch: { title: HELD, found: false, noSection: true, ids: null } } as unknown as QueueCard;

/** An account holding exactly the rights named. */
function holding(rights: Right[]): Rights {
  const role = { id: "r", name: "r", kind: "ordinary", rights } as Schemas["Role"];
  return rightsOf({ id: "a", name: "a", email: "a@example.invalid", avatar: "", role, signInKind: "plex",
    language: "en", forbiddenWrites: [] });
}

beforeEach(() => {
  held.rights = null;
  held.pending = [];
});

/** What one component draws over one card, in French. */
async function drawn(load: () => Promise<() => unknown>, shown: QueueCard = card): Promise<string> {
  const Component = (await load()) as () => null;
  held.cards = [shown];
  await i18next.changeLanguage("fr");
  const markup = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(Component)));
  // A CARD'S ACTS ARE ITS PANEL'S, read after the tab that draws the card.
  return load as unknown === todo ? markup + await todoActsMarkup([shown], [], (held.rights ?? undefined) as never) : markup;
}

/** The visible words of a markup. */
const wordsOf = (markup: string) => markup.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");

/** The words of the one button that carries a verb: what binds a label to what the tap sends. */
function buttonWords(markup: string, attribute: string): string[] {
  return [...markup.matchAll(/<button\b([^>]*)>([\s\S]*?)<\/button>/g)]
    .filter(([, attributes]) => attributes.includes(`${attribute}="`))
    .map(([, , inside]) => wordsOf(inside).trim());
}

/** What the panel reads: the queue holding one card, no follow, no incomplete show, no library copy. */
function cacheOf(shown: QueueCard) {
  const queue = { takeable: [], inFlight: [], blocked: [shown], arrivals: [] };
  return {
    held: <Result,>(key: readonly unknown[]) => (key[0] === "queue" ? queue
      : JSON.stringify(key).includes("membership") ? { inLibrary: false }
      : /status|season/i.test(JSON.stringify(key)) ? undefined : []) as Result,
  };
}

/** The panel's facts as they are really read from the queue, never built by hand. */
function panelFacts(shown: QueueCard): FollowFacts {
  const facts = followFacts({ title: FOLDER, own: () => true, card: shown }, cacheOf(shown));
  if (facts === null) throw new Error("the panel has no facts");
  return facts;
}

/** The panel's acts over those facts, each with the verb it sends and the words it wears. */
function panelActs(shown: QueueCard) {
  const facts = panelFacts(shown);
  return [primaryAction(facts), ...secondaryActions(facts)]
    .flatMap((act) => (act === null ? [] : [{ verb: Object.keys(act.target ?? {})[0], text: act.text, icon: act.icone }]));
}

const resolution = async () => (await import("./resolution-screen")).ResolutionScreen;
const todo = async () => (await import("./todo-tab")).TodoTab;

describe("the card of a folder Plex shows no item for", () => {
  it("says nothing was found, names the title searched, and never says « à confirmer »", async () => {
    await i18next.changeLanguage("fr");
    const words = wordsOf(mediumCardMarkup(card));
    expect(words).toContain(`Plex ne montre pas ce qui a été rangé. Recherché : « ${HELD} ».`); // french-ok: the rendered copy the test asserts, fr.json's words
    expect(words).toContain("vérification dans Plex — introuvable"); // french-ok: the rendered copy the test asserts, fr.json's words
    expect(words).not.toContain("à confirmer"); // french-ok: the rendered copy the test asserts, fr.json's words
    expect(words).not.toContain("reconnu");
  });

  it("offers « Corriger » and « Revérifier » from its card in « À traiter », never « Confirmer »", async () => {
    const markup = await drawn(todo);
    expect(markup).toContain(`data-plex-correct="${FOLDER}"`);
    expect(markup).toContain(`data-journey-requeue="${FOLDER}"`);
    expect(markup).not.toContain("data-plex-confirm");
    expect(buttonWords(markup, "data-plex-correct")).toEqual(["Corriger"]);
    expect(buttonWords(markup, "data-journey-requeue")).toEqual(["Revérifier"]); // french-ok: the rendered copy the test asserts, fr.json's words
    expect(wordsOf(markup)).not.toContain("Confirmer"); // french-ok: the rendered copy the test asserts, fr.json's words
  });

  it("says on the sheet whether the episode itself is checked", async () => {
    const { stageName } = await import("./panel-journey");
    expect(stageName("verified", { ...card, season: 1, episode: 13 })).toBe(i18next.t("surfaces.ladder.verifiedEpisode"));
    expect(stageName("verified", { ...card, season: 1, episode: null })).toBe(i18next.t("surfaces.ladder.verifiedSeason"));
    expect(stageName("verified", undefined)).toBe(i18next.t("surfaces.ladder.rungs.verified"));
  });

  it("never says « vérifié dans Plex » alone on its panel's chip", async () => {
    await i18next.changeLanguage("fr");
    expect(panelFacts(card).stage).toBe("vérification dans Plex — introuvable"); // french-ok: the rendered copy the test asserts, fr.json's words
  });

  it("offers the same two acts in its panel, each under its own words, from the facts really read", async () => {
    await i18next.changeLanguage("fr");
    const acts = panelActs(card);
    expect(acts.filter((act) => act.verb === "plex-correct").map((act) => act.text))
      .toEqual(["Corriger le match Plex"]); // french-ok: the rendered copy the test asserts, fr.json's words
    expect(acts.filter((act) => act.verb === "journey-requeue").map((act) => act.text))
      .toEqual(["Revérifier dans Plex"]); // french-ok: the rendered copy the test asserts, fr.json's words
    expect(acts[0].verb).toBe("plex-correct");
    expect(acts.map((act) => act.verb)).not.toContain("plex-confirm");
  });

  it("wears one chip on its card and in its panel: the same words in the same tone", async () => {
    await i18next.changeLanguage("fr");
    const [, tone, words] = /data-part="chip" data-tone="([^"]*)">([^<]*)</.exec(mediumCardMarkup(card)) ?? [];
    const panel = producerFor("journey")?.("tunnel-1", cacheOf(card));
    expect(panel?.puce).toEqual([tone, words]);
  });

  it("gives « Revérifier » and « Voir le parcours » each their own icon", async () => {
    await i18next.changeLanguage("fr");
    const icons = panelActs(card).filter((act) => ["journey-requeue", "journey"].includes(act.verb));
    expect(icons.map((act) => act.verb)).toEqual(["journey-requeue", "journey"]);
    expect(icons[0].icon).not.toBe(icons[1].icon);
  });

  it("offers the confirmation again in its panel once Plex did find an item, the check last", () => {
    const verbs = panelActs(disagreeing).map((act) => act.verb);
    expect(verbs[0]).toBe("plex-confirm");
    expect(verbs.indexOf("journey-requeue")).toBeGreaterThan(verbs.indexOf("plex-correct"));
    expect(verbs).toContain("plex-correct");
  });
});

describe("a folder no section of Plex covers", () => {
  it("says so on its card and on the resolution screen", async () => {
    await i18next.changeLanguage("fr");
    const words = wordsOf(mediumCardMarkup(sectionless)).replace(/&#0?39;/g, "'");
    expect(words).toContain(wordsOf(i18next.t("surfaces.card.plexNoSection", { title: HELD })));
    expect(words).toContain("aucune section"); // french-ok: the rendered copy the test asserts, fr.json's words
    expect(await drawn(resolution, sectionless))
      .toContain(i18next.t("screens.resolution.plexNoSection").replace(/'/g, "&#x27;"));
  });

  it("offers the check again and the way out, never a correction Plex has no item for", async () => {
    for (const load of [todo, resolution]) {
      const markup = await drawn(load, sectionless);
      expect([...markup.matchAll(/data-(plex-correct|journey-requeue|plex-abandon|plex-confirm)="/g)].map(([, verb]) => verb))
        .toEqual(["journey-requeue", "plex-abandon"]);
    }
    expect(panelActs(sectionless).map((act) => act.verb).filter((verb) => verb !== undefined && /plex|requeue/.test(verb)))
      .toEqual(["journey-requeue", "plex-abandon"]);
  });
});

// « Plex l'a reconnu comme « Paris Jamais Vu », pas comme ce titre » named the file's own name as another medium.
describe("a folder whose item Plex recognised as nothing", () => {
  it("says so on its card, with what « Corriger » does of it", async () => {
    await i18next.changeLanguage("fr");
    const words = wordsOf(mediumCardMarkup(unrecognised)).replace(/&#0?39;/g, "'");
    expect(words).toContain(wordsOf(i18next.t("surfaces.card.plexUnrecognised", { title: HELD })));
    expect(words).toContain("vérification dans Plex — non reconnu"); // french-ok: the rendered copy the test asserts, fr.json's words
    expect(words).not.toContain(wordsOf(i18next.t("surfaces.card.plexMatch", { title: HELD })));
    expect(panelFacts(unrecognised).stage).toBe("vérification dans Plex — non reconnu"); // french-ok: the rendered copy the test asserts, fr.json's words
  });

  it("offers « Corriger », « Revérifier » and « Abandonner », never a confirmation", async () => {
    for (const load of [todo, resolution]) {
      const markup = await drawn(load, unrecognised);
      expect([...markup.matchAll(/data-(plex-correct|journey-requeue|plex-abandon|plex-confirm)="/g)].map(([, verb]) => verb))
        .toEqual(["plex-correct", "journey-requeue", "plex-abandon"]);
    }
    expect(panelActs(unrecognised).map((act) => act.verb)).toEqual(expect.arrayContaining(["plex-correct", "journey-requeue", "plex-abandon"]));
    expect(panelActs(unrecognised).map((act) => act.verb)).not.toContain("plex-confirm");
  });

  it("says so on the resolution screen", async () => {
    expect(await drawn(resolution, unrecognised))
      .toContain(i18next.t("screens.resolution.plexUnrecognised").replace(/'/g, "&#x27;"));
  });
});

describe("the resolution screen of a folder Plex shows no item for", () => {
  const screen = () => drawn(resolution);

  it("says nothing was found and shows the title searched, its identity beside it", async () => {
    const words = wordsOf(await screen());
    expect(words).toContain("Plex ne montre pas ce qui a été rangé : il n&#x27;y a rien à confirmer."); // french-ok: the rendered copy the test asserts, fr.json's words
    // THE CARD'S OWN TITLE, never the page's words: the folder printed above it starts with the same.
    const titles = [...(await screen()).matchAll(/data-part="card\/title"[^>]*>([^<]*)</g)].map(([, title]) => title);
    expect(titles).toEqual([HELD]);
    expect(words).toContain("Titre cherché · TVDB 382389"); // french-ok: the rendered copy the test asserts, fr.json's words
  });

  it("offers « Corriger » and « Revérifier », and no door to a confirmation or another identity", async () => {
    const markup = await screen();
    expect(markup).toContain(`data-plex-correct="${FOLDER}"`);
    expect(markup).toContain(`data-journey-requeue="${FOLDER}"`);
    expect(buttonWords(markup, "data-plex-correct")).toEqual(["Corriger"]);
    expect(buttonWords(markup, "data-journey-requeue")).toEqual(["Revérifier"]); // french-ok: the rendered copy the test asserts, fr.json's words
    for (const door of ["data-plex-confirm", "data-leave", "data-resolve=", "data-manual", "data-not-media"]) {
      expect(markup, door).not.toContain(door);
    }
  });
  it("leaves the space under its acts to the section that follows, which keeps its own", async () => {
    // Nothing stands between the acts and the next heading here: a bottom margin of theirs stacks on its top one.
    const [, classes] = /<div class="([^"]*)" data-part="sheet\/actions"/.exec(await screen()) ?? [];
    expect(classes.split(" ")).toContain("mb-0");
    expect(classes.split(" ")).not.toContain("mb-7");
  });
});

describe("the two acts follow the account's rights (§17: an act it may not exercise is absent)", () => {
  const askedBy = (id: string) => ({ ...card, requesters: [{ id, name: id }] }) as unknown as QueueCard;
  const cases: { who: string; rights: Right[]; by: string; correct: boolean; recheck: boolean }[] = [
    { who: "pipeline control and own pilot, on its own card", rights: ["pipeline.control", "acquisition.pilot.own"],
      by: "a", correct: true, recheck: true },
    { who: "no pipeline control", rights: ["acquisition.pilot.any"], by: "a", correct: false, recheck: true },
    { who: "no pilot right", rights: ["pipeline.control"], by: "a", correct: true, recheck: false },
    { who: "own pilot only, on another account's card", rights: ["pipeline.control", "acquisition.pilot.own"],
      by: "other", correct: true, recheck: false },
    { who: "neither right", rights: [], by: "a", correct: false, recheck: false },
  ];

  for (const { who, rights, by, correct, recheck } of cases) {
    for (const [surface, load, row] of [["card", todo, "act"], ["resolution screen", resolution, "sheet/actions"]] as const) {
      it(`on the ${surface}, with ${who}`, async () => {
        held.rights = holding(rights);
        const markup = await drawn(load, askedBy(by));
        expect(markup.includes(`data-plex-correct="${FOLDER}"`)).toBe(correct);
        expect(markup.includes(`data-journey-requeue="${FOLDER}"`)).toBe(recheck);
        expect(markup.includes(`data-part="${row}"`)).toBe(correct || recheck);
      });
    }
  }
});

describe("« Abandonner », the third act: the way out when Plex never shows the item", () => {
  const WORD = "Abandonner"; // french-ok: the rendered copy the test asserts, fr.json's words

  for (const [surface, load] of [["its card in « À traiter »", todo], ["the resolution screen", resolution]] as const) {
    it(`is offered on ${surface}, about that folder, after the two others`, async () => {
      const markup = await drawn(load);
      expect(buttonWords(markup, "data-plex-abandon")).toEqual([WORD]);
      expect(markup).toContain(`data-plex-abandon="${FOLDER}"`);
      expect([...markup.matchAll(/data-(plex-correct|journey-requeue|plex-abandon)="/g)].map(([, verb]) => verb))
        .toEqual(["plex-correct", "journey-requeue", "plex-abandon"]);
      // NEVER THE QUARANTINE: the folder is filed, and `journey-abandon` discards a staged one.
      expect(markup).not.toContain("data-journey-abandon");
    });
  }

  it("is offered in its panel, under the same word and as a destructive act", async () => {
    await i18next.changeLanguage("fr");
    const facts = panelFacts(card);
    const acts = [primaryAction(facts), ...secondaryActions(facts)].filter((act) => act !== null);
    expect(acts.filter((act) => act.target?.["plex-abandon"] === FOLDER).map((act) => [act.text, act.ton]))
      .toEqual([[WORD, "danger"]]);
    expect(acts.map((act) => Object.keys(act.target ?? {})[0])).not.toContain("journey-abandon");
  });

  it("is not offered once Plex did find an item: that match is confirmed or corrected", async () => {
    await i18next.changeLanguage("fr");
    expect(panelActs(disagreeing).map((act) => act.verb)).not.toContain("plex-abandon");
    for (const load of [todo, resolution]) {
      expect(await drawn(load, disagreeing)).not.toContain("data-plex-abandon");
    }
  });

  for (const [rights, offered] of [[["pipeline.control"], true], [["acquisition.pilot.any"], false]] as const) {
    for (const [surface, load] of [["card", todo], ["resolution screen", resolution]] as const) {
      it(`on the ${surface}, with ${rights[0]} alone, is ${offered ? "offered" : "absent"}`, async () => {
        held.rights = holding([...rights]);
        expect((await drawn(load)).includes(`data-plex-abandon="${FOLDER}"`)).toBe(offered);
      });
    }
  }
});

describe("the screen keeps its ways out when the not-found block does not apply", () => {
  const EXITS = ["data-leave", "data-manual", "data-not-media"];
  /** The not-found sentence as the screen writes it, read from the resources. */
  const nothingFoundSentence = () => i18next.t("screens.resolution.plexNotFound").replace(/'/g, "&#x27;");

  /** The control of the two cases below: the sentence they look for is drawn when the block applies. */
  const drawsNothingFound = async () => expect(await drawn(resolution)).toContain(nothingFoundSentence());

  it("keeps the pick and every exit when Plex did find an item, another one than held", async () => {
    await drawsNothingFound();
    const markup = await drawn(resolution, disagreeing);
    for (const door of ["data-resolve=", ...EXITS, 'data-part="guidance"']) expect(markup, door).toContain(door);
    expect(markup).not.toContain(nothingFoundSentence());
  });

  it("keeps every exit while a decision waits on the folder, whatever Plex found", async () => {
    await drawsNothingFound();
    held.pending = [{ folder: FOLDER, reason: "low_confidence", candidates: [] }];
    const markup = await drawn(resolution);
    for (const door of [...EXITS, 'data-part="guidance"']) expect(markup, door).toContain(door);
    expect(markup).not.toContain(nothingFoundSentence());
  });
});
