// A verb opened from a decision addresses the decision's staged medium, never its folder's name:
// « Corriger » on an identification the engine made alone, and « Ce n'est pas un média » on the
// candidates screen. A decision that names no staged medium is not offered the act.
//
// WHAT MAKES THIS NON-VACUOUS. On real data a `mediaId` is the staging's own opaque id and the folder
// names nothing the server knows. Every `mediaId` here differs from its folder, and the addresses
// sent are read off the real verbs, run as the tap runs them; what is offered is read off the
// rendered block and screen. A TAP IS MADE ON THE RENDERED MARKUP: the button's `data-*` attributes
// become the element's `dataset` by the DOM's own rule, and the verb is the attribute `lib/verbs`
// answers — so a drifted attribute name, on the screen or in the choice panel, falls here
// (review of torrent-mate#989, finding 4).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const FOLDER = "Furious.S01E01.MULTi.1080p.WEB-DL";
const MEDIUM = "5f1e0c3a9b2d4e67";

type Verb = (value: string, element?: HTMLElement) => void;
type Choice = { blocs: { actions: { target: Record<string, string> }[] }[] };

// Every write's method and address, the messages shown, the screens opened, the verbs declared and
// the panel producers, and what the rendered surfaces read.
const held = vi.hoisted(() => ({
  addressed: [] as string[],
  shown: [] as string[],
  opened: [] as string[],
  verbs: new Map<string, Verb>(),
  producers: new Map<string, (subject: string) => unknown>(),
  produced: [] as string[],
  client: undefined as unknown,
  pending: [] as unknown[],
  settled: [] as unknown[],
  state: {} as Record<string, unknown>,
  asked: [] as string[],
  identity: undefined as unknown,
  answer: undefined as unknown,
  refusal: undefined as unknown,
  unread: null as "staging" | "queue" | null,
  // The cards the screen reads: a folder no list names is said not to be there, and offers nothing.
  cards: [] as { title: string; mediaId: string | null }[],
}));

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  send: async (method: string, address: string) => {
    held.addressed.push(`${method} ${address}`);
    if (held.refusal !== undefined) throw held.refusal;
    if (held.answer !== undefined) return held.answer;
    return { ok: true, destination: "Docs", mediaId: "0a1b2c3d4e5f6071" };
  },
  read: async (address: string, query?: URLSearchParams) => {
    if (address !== "/api/v1/library/identity") return [{ name: "Docs" }];
    held.asked.push(String(query));
    if (held.refusal !== undefined) throw held.refusal;
    return held.identity;
  },
  isRequestFailure: (error: unknown) => error !== undefined && error === held.refusal,
  get sharedQueryClient() {
    return held.client;
  },
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: Verb) => void held.verbs.set(name, run),
}));
vi.mock("../../ui/panel/contract", async (original) => ({
  ...(await original<typeof import("../../ui/panel/contract")>()),
  registerProducer: (kind: string, registration: { produce: (subject: string) => unknown }) =>
    void held.producers.set(kind, registration.produce),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: (shown: { message: string }) => held.shown.push(shown.message) },
  panel: { close: () => undefined, isOpen: () => true, produce: (_: string, subject: string) => held.produced.push(subject) },
  screens: { resolution: (folder: string) => held.opened.push(folder) },
  bridge: { back: () => undefined, rewind: () => undefined },
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  redraw: () => undefined,
}));
vi.mock("../../lib/engine-drawing", () => ({
  useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }),
  posterArtwork: () => ({ source: undefined, icon: "", label: "?" }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => held.state,
  useStoreContent: () => 0,
  store: {
    read: () => ({ state: held.state }),
    write: (patch: Record<string, unknown>) => void Object.assign(held.state, patch),
    touch: () => undefined,
  },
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
    stagedMediumOf: real.stagedMediumOf,
    stagedMediaAddress: real.stagedMediaAddress,
    heldMediaIdOf: real.heldMediaIdOf,
    useStaging: () => held.unread === "staging" ? { isError: true, isPending: false, data: undefined, error: null, refetch: () => undefined }
      : { data: { stuck: held.cards, moving: [], settled: [] } },
    useAcquisitionQueue: () => held.unread === "queue" ? { isError: true, isPending: false, data: undefined, error: null, refetch: () => undefined }
      : { data: { takeable: [], inFlight: [], blocked: [], arrivals: [] } },
  };
});
vi.mock("./decision-queries", () => ({
  DECISIONS_RIGHTS: ["acquisition.request"], useDecisionsAwaited: () => false,
  useDecisions: () => ({ data: { pending: held.pending, settled: held.settled } }),
}));
vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ folder: "Furious.S01E01.MULTi.1080p.WEB-DL" }), useSearch: () => ({}) }));

const { installCorrectVerb } = await import("./correct-verb");
await import("./not-media-verb");
const { DecisionBlock } = await import("./decision-block");
const { ResolutionScreen } = await import("./resolution-screen");
const { PanelContent } = await import("../../ui/panel/index");

/** Lets the detached promises settle. */
const settle = () => new Promise((done) => setTimeout(done, 20));

/** A decision the engine or the operator settled, as the server serves it. */
function settledDecision(settledBy: "engine" | "operator", mediaId: string | null) {
  return {
    id: "decision-7", folder: FOLDER, mediaId, kind: "show", title: "Furious", reason: "low_confidence",
    state: "resolved", at: 1, candidates: [], settledBy,
  };
}

/** What is read of a medium of the library before its correction. */
function identity(over: Record<string, unknown> = {}) {
  return {
    kind: "show", title: "Furious", year: null, seen: "state", candidates: [],
    folders: [{ path: FOLDER, disk: "Disk1", files: [{ name: "tvshow.nfo", part: "sheet" }], standing: null }], ...over,
  };
}

/** A decision waiting, as the server serves it. */
function pendingDecision(mediaId: string | null) {
  return { folder: FOLDER, mediaId, kind: "show", title: "Furious", reason: "low_confidence", at: 1, candidates: [] };
}

/** An element a tap reached, as `lib/verbs` hands it: only its dataset is read. */
const tapped = (dataset: Record<string, string>) => ({ dataset }) as unknown as HTMLElement;

/** The characters React escapes in an attribute's value, and what each stands for. */
const ENTITIES: Record<string, string> = { "&amp;": "&", "&quot;": '"', "&#x27;": "'", "&lt;": "<", "&gt;": ">" };

/**
 * The `data-*` attributes of the first button of the markup carrying one attribute, as its
 * element's `dataset` reads them: `data-staged-medium` arrives as `stagedMedium` (the DOM's rule).
 *
 * @param markup The rendered markup.
 * @param attribute The attribute the button carries, its `data-` prefix included.
 * @returns The dataset, or null where no such button is drawn.
 */
function datasetOf(markup: string, attribute: string): Record<string, string> | null {
  const button = [...markup.matchAll(/<button\b([^>]*)>/g)].map((match) => match[1])
    .find((attributes) => new RegExp(`\\s${attribute}="`).test(attributes));
  if (button === undefined) return null;
  const dataset: Record<string, string> = {};
  for (const [, name, value] of button.matchAll(/\sdata-([a-z0-9-]+)="([^"]*)"/g)) {
    const key = name.replace(/-([a-z])/g, (_whole, letter: string) => letter.toUpperCase());
    dataset[key] = value.replace(/&(?:amp|quot|#x27|lt|gt);/g, (entity) => ENTITIES[entity]);
  }
  return dataset;
}

/**
 * Taps the rendered button carrying one verb, as `lib/verbs` answers it: the verb's value and the
 * element are read off the markup.
 *
 * @param markup The rendered markup.
 * @param verb The verb, in its markup spelling (`not-media`, `reclassify`).
 */
function tapRendered(markup: string, verb: string): void {
  const dataset = datasetOf(markup, `data-${verb}`);
  if (dataset === null) throw new Error(`no button carries data-${verb}`);
  const key = verb.replace(/-([a-z])/g, (_whole, letter: string) => letter.toUpperCase());
  held.verbs.get(verb)?.(dataset[key], tapped(dataset));
}

/**
 * The choice panel « Ce n'est pas un média » opened, drawn by the real panel constructor.
 *
 * @returns Its markup.
 */
function drawnChoice(): string {
  (held.client as QueryClient).setQueryData(["/api/v1/staging/destinations"], [{ name: "Docs" }]);
  const [subject] = held.produced;
  const descriptor = held.producers.get("not-media")?.(subject) as Parameters<typeof PanelContent>[0]["descriptor"];
  return renderToStaticMarkup(createElement(PanelContent, { descriptor }));
}

/**
 * Taps « Corriger » on the block of one settled decision the cache holds.
 *
 * @param decision The settled decision.
 */
async function correct(decision: ReturnType<typeof settledDecision>): Promise<void> {
  const client = held.client as QueryClient;
  client.setQueryData(["/api/v1/decisions/"], { pending: [], settled: [decision] });
  installCorrectVerb(client);
  held.verbs.get("decision-correct")?.(decision.id);
  await settle();
}

/** The settled decision's block, drawn in French. */
function drawnBlock(): string {
  return renderToStaticMarkup(createElement(DecisionBlock, { subject: { title: "Furious", folder: FOLDER } }));
}

/** The block a medium's sheet draws, the medium addressed by its number. */
function drawnOn(kind: "movie" | "show" | null, ids: Record<string, number>): string {
  return renderToStaticMarkup(createElement(DecisionBlock, { subject: { title: "King Kong", ids, kind } }));
}

/** The candidates screen of the decision's folder, drawn in French. */
const drawnScreen = (): string =>
  renderToStaticMarkup(createElement(QueryClientProvider, { client: held.client as QueryClient }, createElement(ResolutionScreen)));

/** The attributes of the screen's « Ce n'est pas un média » button, or null where it is not drawn. */
function notMediaButton(markup: string): string | null {
  return /<button\b([^>]*data-not-media="[^>]*)>/.exec(markup)?.[1] ?? null;
}

beforeEach(async () => {
  held.cards = [];
  held.addressed.length = 0;
  held.asked.length = 0;
  held.identity = undefined;
  held.shown.length = 0;
  held.opened.length = 0;
  held.produced.length = 0;
  held.pending = [];
  held.settled = [];
  held.answer = undefined;
  held.refusal = undefined;
  held.unread = null;
  held.state = { scen: "", phase: "ready" };
  held.client = new QueryClient();
  await i18next.changeLanguage("fr");
});

describe("« Corriger » on an identification the engine made alone", () => {
  it("enqueues the decision's staged medium, never its folder, then opens the folder's screen", async () => {
    await correct(settledDecision("engine", MEDIUM));
    expect(held.addressed).toEqual([`POST /api/v1/staging/media/${MEDIUM}/enqueue`]);
    expect(held.opened).toEqual([FOLDER]);
  });

  // FILED SINCE THE SCREEN WAS READ: its decision moved to its library folder, and opened on the staging one the
  // screen said « aucun média identifié » (replay of 2026-12-28, D2).
  it("opens the operator's own choice on the folder the server answered", async () => {
    const library = "/disk/shows/Furious (2023)";
    held.answer = { decisionId: "decision-7", folder: library, candidatesCount: 2 };
    await correct(settledDecision("operator", MEDIUM));
    expect(held.addressed).toEqual(["POST /api/v1/decisions/decision-7/reopen"]);
    expect(held.opened).toEqual([library]);
  });

  // A DECISION'S FOLDER IS A PATH on the real server: « /medias/staging/… » was the name of what waits its turn.
  it("says what waits its turn by its title, never by its path", async () => {
    held.answer = { status: "queued", act: "act-1" };
    await correct({ ...settledDecision("engine", MEDIUM), folder: "/medias/staging/001-MOVIES/Winter Harbour (2021)" });
    expect(held.opened).toEqual([]);
    expect(held.shown).toEqual([i18next.t("acts.taken", { what: i18next.t("acts.what.enqueue_staged"), title: "Winter Harbour" })]);
  });

  // OPENING WRITES NOTHING on a filed medium: re-opened by the tap, a screen looked at and left kept the film in
  // « À traiter » and took « Corriger » off its sheet (replay of 2026-12-28, second pass).
  it.each(["engine", "operator"] as const)("only reads a filed medium the %s identified, names its files, and opens it", async (by) => {
    held.settled = [settledDecision(by, null)];
    expect(drawnBlock()).toContain('data-decision-correct="decision-7"');
    held.identity = identity({ candidates: [{ provider: "tmdb", id: 334, title: "Magnolia", score: 0.5, year: null, poster: null }] });
    await correct(settledDecision(by, null));
    expect(held.addressed).toEqual([]);
    expect(held.asked).toEqual(["decisionId=decision-7&search=1"]);
    expect(held.opened).toEqual([FOLDER]);
    const drawn = drawnScreen();
    expect(drawn).toContain("Magnolia");
    expect(drawn).toContain(i18next.t("screens.resolution.correctBody").split("'")[0]);
    expect(drawn).not.toContain("data-leave");
    // THE FILES BEFORE THE CANDIDATES: they are what the choice moves.
    expect(drawn.indexOf("tvshow.nfo")).toBeGreaterThan(0);
    expect(drawn.indexOf("tvshow.nfo")).toBeLessThan(drawn.indexOf("Magnolia"));
  });

  it("opens nothing on a medium that could not be read, and says why", async () => {
    held.refusal = { status: 503, detail: "", code: "library.unavailable" };
    await correct(settledDecision("engine", null));
    expect(held.opened).toEqual([]);
    expect(held.shown.at(-1)).toBe(i18next.t("refusals.library.unavailable"));
  });

  it("offers no choice on a medium whose disk is not there", async () => {
    held.settled = [settledDecision("engine", null)];
    held.identity = identity({ folders: [{ path: FOLDER, disk: "Disk2", files: [], standing: "disk_away" }] });
    await correct(settledDecision("engine", null));
    const drawn = drawnScreen();
    expect(drawn).toContain("Disk2");
    expect(drawn).not.toContain("data-manual");
  });

  // A film's video and its subtitles take the new title: the screen said that they « ne bougent pas ».
  it("says that the files are renamed too where none is set aside", async () => {
    held.identity = identity({ folders: [{ path: FOLDER, disk: "Disk1", files: [], standing: null }] });
    await correct(settledDecision("engine", null));
    const drawn = drawnScreen();
    expect(drawn).toContain("renomme le dossier et les fichiers"); // french-ok: the words of the catalogue
    expect(drawn).not.toContain("ne bougent pas"); // french-ok: the words this one replaces
    // NO HEADING OVER NOTHING: « 0 fichier sera mis de côté », in bold, stood above that sentence.
    expect(drawn).not.toContain(i18next.t("screens.resolution.former.heading", { count: 0 }));
  });

  it("folds the files of a show beyond the first ones, and names them all", async () => {
    const files = Array.from({ length: 9 }, (_, episode) => ({ name: `Saison 01/S01E0${episode + 1}.nfo`, part: "episode_sheet" }));
    held.settled = [settledDecision("engine", null)];
    held.identity = identity({ folders: [{ path: FOLDER, disk: "Disk1", files, standing: null }] });
    await correct(settledDecision("engine", null));
    const drawn = drawnScreen();
    for (const { name } of files) expect(drawn).toContain(name);
    expect(drawn).toContain(i18next.t("screens.resolution.former.heading", { count: 9 }));
    expect(drawn).toContain(i18next.t("screens.resolution.former.others", { count: 4 }));
  });

  it("draws a filed medium's settled decision, with no candidate, on a screen no « Corriger » opened", () => {
    held.settled = [settledDecision("engine", null)];
    expect(drawnScreen()).toContain(i18next.t("screens.resolution.settledHere").split("'")[0]);
  });

  it("says a medium being filed is, and where its correction goes on", async () => {
    held.refusal = { status: 409, detail: "", code: "decision.filing" };
    await correct(settledDecision("engine", MEDIUM));
    expect(held.opened).toEqual([]);
    expect(held.shown).toEqual([i18next.t("refusals.decision.filing")]);
    expect(held.shown[0]).toContain("médiathèque");
  });

  it("re-opens the operator's own choice by its id even where it names a staged medium", async () => {
    held.settled = [settledDecision("operator", MEDIUM)];
    expect(drawnBlock()).toContain('data-decision-correct="decision-7"');
    await correct(settledDecision("operator", MEDIUM));
    expect(held.addressed).toEqual(["POST /api/v1/decisions/decision-7/reopen"]);
  });

  it("enqueues the medium of the rendered block's own « Corriger », tapped there", async () => {
    const client = new QueryClient();
    client.setQueryData(["/api/v1/decisions/"], { pending: [], settled: [settledDecision("engine", MEDIUM)] });
    installCorrectVerb(client);
    held.settled = [settledDecision("engine", MEDIUM)];
    tapRendered(drawnBlock(), "decision-correct");
    await settle();
    expect(held.addressed).toEqual([`POST /api/v1/staging/media/${MEDIUM}/enqueue`]);
  });
});

describe("« Corriger » on a medium no decision was ever recorded for", () => {
  const block = (over: Record<string, unknown> = {}) => renderToStaticMarkup(createElement(DecisionBlock, {
    subject: { title: "Furious", ids: { tvdb: 81189, imdb: "tt1" }, kind: "show", owned: true, ...over },
  }));

  it("is offered on the sheet of a medium the library holds, and opens it by what the sheet names", async () => {
    installCorrectVerb(held.client as QueryClient);
    held.identity = identity();
    tapRendered(block(), "library-correct");
    await settle();
    expect(held.asked).toEqual(["provider=tvdb&providerId=81189&kind=show&search=1"]);
    expect(held.addressed).toEqual([]);
    expect(held.opened).toEqual([FOLDER]);
    expect(drawnScreen()).toContain("tvshow.nfo");
  });

  it("is offered beside a decision too: every folder of the medium is corrected", () => {
    held.settled = [{ ...settledDecision("operator", null), choice: { provider: "tvdb", id: 81189, title: "Furious", via: "pick", poster: null } }];
    expect(block()).toContain('data-library-correct="show:tvdb:81189"');
    expect(block()).not.toContain("data-decision-correct");
  });

  it("is not offered on what the library does not hold", () => {
    expect(block({ owned: false })).toBe("");
  });

  // A remake, or the film of a show, waits under the same title: the sheet of the one filed lost its button, and what
  // had been decided of it.
  it("stays offered while a question of the same title waits, with the decision its ids name", () => {
    held.pending = [pendingDecision(null)];
    expect(block()).toContain('data-library-correct="show:tvdb:81189"');
    held.settled = [{ ...settledDecision("operator", null), choice: { provider: "tvdb", id: 81189, title: "Furious", via: "pick", poster: null } }];
    expect(block()).toContain('data-part="decision"');
  });
});

describe("« Corriger » where it can do nothing", () => {
  const block = (owned?: boolean) =>
    renderToStaticMarkup(createElement(DecisionBlock, { subject: { title: "Furious", folder: FOLDER, owned } }));

  // A DELETED MEDIUM KEEPS ITS DECISION, and its sheet offered to correct a folder that is no more.
  it("is not offered on a medium the library no longer holds, whose decision is still told", () => {
    held.settled = [settledDecision("operator", null)];
    expect(block(false)).toContain('data-part="decision"');
    expect(block(false)).not.toContain("data-decision-correct");
    expect(block(true)).toContain("data-decision-correct");
    expect(block()).toContain("data-decision-correct");
  });

  it("stays offered on a medium in the staging, which the library does not hold yet", () => {
    held.settled = [settledDecision("operator", MEDIUM)];
    expect(block(false)).toContain("data-decision-correct");
  });

  it("is not offered on a decision another replaced, which cannot be opened again", () => {
    held.settled = [{ ...settledDecision("operator", null), state: "superseded" }];
    expect(block(true)).not.toContain("data-decision-correct");
  });
});

describe("« Ce n'est pas un média » on a decision's candidates screen", () => {
  it("carries the decision's staged medium on the screen's button", () => {
    held.pending = [pendingDecision(MEDIUM)];
    expect(notMediaButton(drawnScreen())).toContain(`data-staged-medium="${MEDIUM}"`);
  });

  it("is not offered where the decision names no staged medium", () => {
    held.pending = [pendingDecision(null)];
    expect(notMediaButton(drawnScreen())).toBeNull();
  });

  it("carries the opening card's staged medium over the decision's, never one left by another screen", () => {
    held.pending = [pendingDecision(MEDIUM)];
    held.state = { ...held.state, resolveTarget: FOLDER, resolveMedium: "cardcardcardcard" };
    expect(notMediaButton(drawnScreen())).toContain('data-staged-medium="cardcardcardcard"');
    held.state = { ...held.state, resolveTarget: "another folder" };
    expect(notMediaButton(drawnScreen())).toContain(`data-staged-medium="${MEDIUM}"`);
  });

  it("files the staged medium the button carried, from the choice it opens, never the folder", async () => {
    held.pending = [pendingDecision(MEDIUM)];
    tapRendered(drawnScreen(), "not-media");
    await settle();
    const [subject] = held.produced;
    (held.client as QueryClient).setQueryData(["/api/v1/staging/destinations"], [{ name: "Docs" }]);
    const choice = held.producers.get("not-media")?.(subject) as Choice;
    const { target } = choice.blocs[0].actions[0];
    expect(target).toEqual({ reclassify: `${FOLDER}|Docs`, "staged-medium": MEDIUM });
    tapRendered(drawnChoice(), "reclassify");
    await settle();
    expect(held.addressed).toEqual([`POST /api/v1/staging/media/${MEDIUM}/reclassify`]);
    expect(held.shown).toEqual([i18next.t("verbs.acquisition.reclassified", { title: FOLDER, destination: "Docs" })]);
  });

  it("draws the button with no medium where no card opened the screen and no decision waits", async () => {
    // NEITHER SPEAKS: the button names nothing, and the tap asks the folder's own held cards.
    held.cards = [{ title: FOLDER, mediaId: null }];
    const markup = drawnScreen();
    expect(notMediaButton(markup)).not.toBeNull();
    expect(notMediaButton(markup)).not.toContain("data-staged-medium");
    (held.client as QueryClient).setQueryData(["/api/v1/staging/media", ""],
      { stuck: [{ title: FOLDER, mediaId: MEDIUM }], moving: [], settled: [] });
    tapRendered(markup, "not-media");
    await settle();
    tapRendered(drawnChoice(), "reclassify");
    await settle();
    expect(held.addressed).toEqual([`POST /api/v1/staging/media/${MEDIUM}/reclassify`]);
  });

  it("refuses the unnamed button's tap where no held card of the folder names a medium", async () => {
    held.cards = [{ title: FOLDER, mediaId: null }];
    tapRendered(drawnScreen(), "not-media");
    await settle();
    expect(held.produced).toEqual([]);
    expect(held.addressed).toEqual([]);
    expect(held.shown).toEqual([i18next.t("verbs.acquisition.failed")]);
  });

  it("files the one medium the folder's held cards serve, where the button said nothing", async () => {
    // A SCREEN NO CARD OPENED AND NO DECISION WAITS ON: the button names nothing, the card in the cache does.
    (held.client as QueryClient).setQueryData(["/api/v1/staging/media", ""],
      { stuck: [{ title: FOLDER, mediaId: MEDIUM }], moving: [], settled: [] });
    held.verbs.get("not-media")?.(FOLDER, tapped({}));
    await settle();
    expect(held.produced).toEqual([`${MEDIUM}|${FOLDER}`]);
  });

  it("refuses at once a tap that names no staged medium: no choice, nothing sent", async () => {
    held.verbs.get("not-media")?.(FOLDER, tapped({ stagedMedium: "" }));
    await settle();
    held.verbs.get("reclassify")?.(`${FOLDER}|Docs`, tapped({}));
    await settle();
    expect(held.produced).toEqual([]);
    expect(held.addressed).toEqual([]);
    expect(held.shown).toEqual([i18next.t("verbs.acquisition.failed"), i18next.t("verbs.acquisition.failed")]);
  });
});

describe("the decision a sheet draws", () => {
  /** A film's decision, chosen as TMDB 244. */
  const chosen = { ...settledDecision("operator", null), kind: "movie",
    choice: { title: "King Kong", provider: "tmdb", id: 244, via: "pick", poster: null } };

  // TMDB NUMBERS FILMS AND SHOWS APART: 244 is one of each, and the show's sheet drew the film's.
  it("is of the sheet's own kind, and none while the kind is unknown", () => {
    held.settled = [chosen];
    expect(drawnOn("movie", { tmdb: 244 })).toContain('data-decision-id="decision-7"');
    expect(drawnOn("show", { tmdb: 244 })).toBe("");
    expect(drawnOn(null, { tmdb: 244 })).toBe("");
  });

  // REFUSED, the library's folder keeps its identity: its own sheet keeps « Corriger », and the sheet of the
  // medium chosen in vain does not open another medium's folder.
  it("stays on the medium the folder is held as where the choice was not applied", () => {
    held.settled = [{ ...chosen, heldAs: { provider: "tmdb", id: 949 } }];
    const own = drawnOn("movie", { tmdb: 949 });
    expect(own).toContain('data-decision-correct="decision-7"');
    expect(own).toContain('data-decision-part="not-applied"');
    expect(drawnOn("movie", { tmdb: 244 })).toBe("");
    held.settled = [{ ...chosen, heldAs: null }];
    expect(drawnOn("movie", { tmdb: 244 })).toBe("");
  });
});

// A FOLDER'S DECISION IS FOUND THROUGH ITS CARD: with the cards unread, « no medium identified » was said of a folder that
// may well have one, over « Laisser tel quel » and « Ce n'est pas un média ».
describe("the candidates screen when the folder's card could not be read", () => {
  it.each(["staging", "queue"] as const)("says so for the %s, and offers no act over it", (unread) => {
    held.unread = unread;
    const html = drawnScreen();
    expect(html).not.toContain(i18next.t("screens.resolution.noMediaIdentified"));
    expect(html).not.toMatch(/data-(leave|not-media|manual)=/);
    expect(html).toContain('data-part="surface-error/retry"');
  });

  it("answers once both are read", () => {
    held.cards = [{ title: FOLDER, mediaId: null }];
    const html = drawnScreen();
    expect(html).toContain("data-manual=");
    expect(html).not.toContain('data-part="surface-error"');
  });
});
