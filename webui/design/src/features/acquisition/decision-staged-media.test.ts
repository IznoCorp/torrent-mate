// A verb opened from a decision addresses the decision's staged medium, never its folder's name:
// « Corriger » on an identification the engine made alone, and « Ce n'est pas un média » on the
// candidates screen. A decision that names no staged medium is not offered the act.
//
// WHAT MAKES THIS NON-VACUOUS. On real data a `mediaId` is the staging's own opaque id and the folder
// names nothing the server knows. Every `mediaId` here differs from its folder, and the addresses
// sent are read off the real verbs, run as the tap runs them; what is offered is read off the
// rendered block and screen.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient } from "@tanstack/react-query";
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
}));

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  send: async (method: string, address: string) => {
    held.addressed.push(`${method} ${address}`);
    return { ok: true, destination: "Docs", mediaId: "0a1b2c3d4e5f6071" };
  },
  read: async () => [{ name: "Docs" }],
  isRequestFailure: () => false,
  get sharedQueryClient() {
    return held.client;
  },
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: Verb) => void held.verbs.set(name, run),
}));
vi.mock("../../ui/panel/contract", () => ({
  registerProducer: (kind: string, registration: { produce: (subject: string) => unknown }) =>
    void held.producers.set(kind, registration.produce),
  registerBlock: () => undefined,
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
  store: { read: () => ({ state: held.state }), touch: () => undefined },
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));
vi.mock("../../lib/queue", async (original) => {
  const real = await original<typeof import("../../lib/queue")>();
  return {
    STAGED_MEDIUM: real.STAGED_MEDIUM,
    carriedMedium: real.carriedMedium,
    stagedMediumOf: real.stagedMediumOf,
    stagedMediaAddress: real.stagedMediaAddress,
    heldMediaIdOf: real.heldMediaIdOf,
    useStaging: () => ({ data: { stuck: [], moving: [], settled: [] } }),
    useAcquisitionQueue: () => ({ data: { takeable: [], inFlight: [], blocked: [], arrivals: [] } }),
  };
});
vi.mock("./decision-queries", () => ({
  useDecisions: () => ({ data: { pending: held.pending, settled: held.settled } }),
}));
vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ folder: "Furious.S01E01.MULTi.1080p.WEB-DL" }) }));

const { installCorrectVerb } = await import("./correct-verb");
await import("./not-media-verb");
const { DecisionBlock } = await import("./decision-block");
const { ResolutionScreen } = await import("./resolution-screen");

/** Lets the detached promises settle. */
const settle = () => new Promise((done) => setTimeout(done, 20));

/** A decision the engine or the operator settled, as the server serves it. */
function settledDecision(settledBy: "engine" | "operator", mediaId: string | null) {
  return {
    id: "decision-7", folder: FOLDER, mediaId, kind: "show", title: "Furious", reason: "low_confidence",
    state: "resolved", at: 1, candidates: [], settledBy,
  };
}

/** A decision waiting, as the server serves it. */
function pendingDecision(mediaId: string | null) {
  return { folder: FOLDER, mediaId, kind: "show", title: "Furious", reason: "low_confidence", at: 1, candidates: [] };
}

/** An element a tap reached, as `lib/verbs` hands it: only its dataset is read. */
const tapped = (dataset: Record<string, string>) => ({ dataset }) as unknown as HTMLElement;

/**
 * Taps « Corriger » on the block of one settled decision the cache holds.
 *
 * @param decision The settled decision.
 */
async function correct(decision: ReturnType<typeof settledDecision>): Promise<void> {
  const client = new QueryClient();
  client.setQueryData(["/api/v1/decisions/"], { pending: [], settled: [decision] });
  installCorrectVerb(client);
  held.verbs.get("decision-correct")?.(decision.id);
  await settle();
}

/** The settled decision's block, drawn in French. */
function drawnBlock(): string {
  return renderToStaticMarkup(createElement(DecisionBlock, { subject: { title: "Furious" } }));
}

/** The candidates screen of the decision's folder, drawn in French. */
const drawnScreen = (): string => renderToStaticMarkup(createElement(ResolutionScreen));

/** The attributes of the screen's « Ce n'est pas un média » button, or null where it is not drawn. */
function notMediaButton(markup: string): string | null {
  return /<button\b([^>]*data-not-media="[^>]*)>/.exec(markup)?.[1] ?? null;
}

beforeEach(async () => {
  held.addressed.length = 0;
  held.shown.length = 0;
  held.opened.length = 0;
  held.produced.length = 0;
  held.pending = [];
  held.settled = [];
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

  it("sends nothing for a decision naming no staged medium, and says there is nothing to correct", async () => {
    await correct(settledDecision("engine", null));
    expect(held.addressed).toEqual([]);
    expect(held.opened).toEqual([]);
    expect(held.shown).toEqual([i18next.t("verbs.decision.correctRefused.gone")]);
  });

  it("is offered on a decision naming its staged medium, and not on one naming none", () => {
    held.settled = [settledDecision("engine", MEDIUM)];
    expect(drawnBlock()).toContain('data-decision-correct="decision-7"');
    held.settled = [settledDecision("engine", null)];
    expect(drawnBlock()).not.toContain("data-decision-correct");
  });

  it("re-opens the operator's own choice by its id, staged medium or none", async () => {
    held.settled = [settledDecision("operator", null)];
    expect(drawnBlock()).toContain('data-decision-correct="decision-7"');
    await correct(settledDecision("operator", null));
    expect(held.addressed).toEqual(["POST /api/v1/decisions/decision-7/reopen"]);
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
    held.verbs.get("not-media")?.(FOLDER, tapped({ stagedMedium: MEDIUM }));
    await settle();
    const [subject] = held.produced;
    (held.client as QueryClient).setQueryData(["/api/v1/staging/destinations"], [{ name: "Docs" }]);
    const choice = held.producers.get("not-media")?.(subject) as Choice;
    const { target } = choice.blocs[0].actions[0];
    expect(target).toEqual({ reclassify: `${FOLDER}|Docs`, "staged-medium": MEDIUM });
    held.verbs.get("reclassify")?.(target.reclassify, tapped({ stagedMedium: target["staged-medium"] }));
    await settle();
    expect(held.addressed).toEqual([`POST /api/v1/staging/media/${MEDIUM}/reclassify`]);
    expect(held.shown).toEqual([i18next.t("verbs.acquisition.reclassified", { title: FOLDER, destination: "Docs" })]);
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
