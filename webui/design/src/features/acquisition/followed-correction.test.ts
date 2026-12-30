// The sheet « Corriger » gives back, from the tap on a candidate to the end of the correction.
//
// THE REPLAY OF 2026-12-30: the choice was applied, and the former sheet said « Ce choix n'est pas appliqué » until the
// page was loaded again. The verb is the real one and so is the block; the decisions are the ones the server serves at
// each moment, put in the cache as its reads do.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { ResolveOutcome } from "../../lib/queue";

const FOLDER = "/disk1/films/King Kong (1976)";
const [KONG, HEAT] = [{ tmdb: 244 }, { tmdb: 949 }];

type Verb = (value: string, element?: HTMLElement) => void;

const held = vi.hoisted(() => ({
  verbs: new Map<string, Verb>(),
  state: {} as Record<string, unknown>,
  landed: undefined as ((outcome: unknown) => void) | undefined,
  undo: undefined as (() => void) | undefined,
  leaves: true,
}));

vi.mock("../../lib/verbs", () => ({ registerVerb: (name: string, run: Verb) => void held.verbs.set(name, run) }));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: (shown: { undo?: () => void }) => { held.undo = shown.undo ?? held.undo; } },
  panel: { close: () => undefined }, screens: {}, bridge: { back: () => undefined }, redraw: () => undefined,
}));
vi.mock("../../lib/when-seen", () => ({ whenSeen: () => undefined }));
vi.mock("../../lib/engine-drawing", () => ({
  useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }),
}));
vi.mock("../../lib/store-access", () => ({
  store: {
    read: () => ({ state: held.state }),
    write: (patch: Record<string, unknown>) => void Object.assign(held.state, patch),
    touch: () => undefined,
  },
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));
vi.mock("../../lib/queue", async (original) => ({
  ...(await original<typeof import("../../lib/queue")>()),
  queueNow: () => ({ takeable: [], stuck: [], moving: [], settled: [], arrivals: [], blocked: [], inFlight: [] }),
  queueActions: {
    pick: (_title: string, _choice: string, _subject: unknown, _identity: unknown, landed: (outcome: unknown) => void) => {
      held.landed = landed;
      return () => held.leaves;
    },
  },
}));

await import("./resolution-verbs");
const { installDecisionLookup } = await import("./decision-queries");
const { DecisionBlock } = await import("./decision-block");
const { forgetFollowedCorrections } = await import("./followed-correction");

let client: QueryClient;
let clock: number;

/** The decision of the folder, as the server serves it. */
const decision = (at: number, id: number, title: string, over: Record<string, unknown> = {}) => ({
  id: "decision-7", folder: FOLDER, mediaId: null, journeyId: "t-1", kind: "movie", title: "Heat", reason: "manual",
  state: "resolved", at, candidates: [], settledBy: "operator",
  choice: { provider: "tmdb", id, title, via: "pick", poster: null }, ...over,
});

/** The server's answer to the read of the decisions, a moment later than the one before. */
function serves(...settled: unknown[]): void {
  clock += 1_000;
  vi.setSystemTime(clock);
  client.setQueryData(["/api/v1/decisions/"], { pending: [], settled });
}

/** The candidate tapped on the screen « Corriger » opened from the sheet of a film. */
function choose(former: Record<string, number>, id: number, title: string): void {
  held.state = { resolveTarget: FOLDER, resolveCorrection: {
    folder: FOLDER, target: { kind: "movie", ref: { provider: "tmdb", providerId: String(former.tmdb) } } } };
  held.verbs.get("resolve")?.(title, { dataset: { provider: "tmdb", providerId: String(id) } } as unknown as HTMLElement);
}

/** What the choice came to, as the queue hands it back. */
function lands(outcome: ResolveOutcome): void {
  clock += 1_000;
  vi.setSystemTime(clock);
  held.landed?.(outcome);
}

/** The block of a film's sheet. */
const sheet = (ids: Record<string, number>, title: string, owned = true): string =>
  renderToStaticMarkup(createElement(QueryClientProvider, { client },
    createElement(DecisionBlock, { subject: { title, ids, kind: "movie", owned } })));

const words = (key: string, values: Record<string, string> = {}) =>
  i18next.t(`surfaces.decision.${key}`, { interpolation: { escapeValue: false }, ...values }).replaceAll("'", "&#x27;");

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  vi.useFakeTimers({ toFake: ["Date"] });
  clock = 1_800_000_000_000;
  client = new QueryClient();
  installDecisionLookup(client);
  forgetFollowedCorrections();
  held.leaves = true;
  serves();
});

describe("the former sheet, after « Choisir »", () => {
  it("says the choice is under way until it is applied, then leads to the new sheet, and never that it was refused", () => {
    choose(HEAT, 244, "King Kong");
    const seen = [sheet(HEAT, "Heat")];
    lands("identified");
    seen.push(sheet(HEAT, "Heat"));
    serves(decision(10, 244, "King Kong", { heldAs: { provider: "tmdb", id: 949 }, applying: true }));
    seen.push(sheet(HEAT, "Heat"));
    for (const drawn of seen) {
      expect(drawn).toContain(words("applying"));
      expect(drawn).toContain("King Kong");
      expect(drawn).not.toContain(words("notApplied"));
      expect(drawn).not.toContain(words("none"));
    }

    serves(decision(10, 244, "King Kong"));
    const done = sheet(HEAT, "Heat");
    expect(done).toContain(words("applied", { title: "King Kong" }));
    expect(done).toMatch(/data-mediasheet="King Kong" data-provider="tmdb" data-provider-id="244" data-kind="movie"/);
    expect(done).not.toContain(words("notApplied"));
    expect(sheet(KONG, "King Kong")).toContain('data-decision-id="decision-7"');
  });

  it("says a choice was not applied once the server says it was refused", () => {
    choose(HEAT, 244, "King Kong");
    lands("identified");
    serves(decision(10, 244, "King Kong", { heldAs: { provider: "tmdb", id: 949 } }));
    expect(sheet(HEAT, "Heat")).toContain(words("notApplied"));
    expect(sheet(HEAT, "Heat")).not.toContain(words("applying"));
  });

  it.each<[string, () => void]>([
    ["undone", () => held.undo?.()],
    ["refused by the server", () => lands("refused")],
    ["refused with its reason", () => lands({ refused: "why" })],
  ])("is what it was once the choice is %s", (_how, ends) => {
    const before = sheet(HEAT, "Heat");
    choose(HEAT, 244, "King Kong");
    expect(sheet(HEAT, "Heat")).not.toBe(before);
    ends();
    expect(sheet(HEAT, "Heat")).toBe(before);
  });

  it("keeps saying it under way when the undo came too late, or the network is away", () => {
    held.leaves = false;
    choose(HEAT, 244, "King Kong");
    held.undo?.();
    lands("held");
    serves();
    expect(sheet(HEAT, "Heat")).toContain(words("applying"));
  });

  it("reads the same decision settled again as an answer to the last choice, never to one before it", () => {
    serves(decision(10, 244, "King Kong", { heldAs: { provider: "tmdb", id: 949 } }));
    choose(HEAT, 244, "King Kong");
    expect(sheet(HEAT, "Heat")).toContain(words("applying"));
    serves(decision(20, 244, "King Kong"));
    expect(sheet(HEAT, "Heat")).toContain(words("applied", { title: "King Kong" }));
  });

  it("is the film's own again once it is corrected back", () => {
    choose(HEAT, 244, "King Kong");
    lands("identified");
    serves(decision(10, 244, "King Kong"));
    choose(KONG, 949, "Heat");
    lands("identified");
    serves(decision(20, 949, "Heat"));
    expect(sheet(HEAT, "Heat")).toContain('data-decision-id="decision-7"');
    expect(sheet(HEAT, "Heat")).not.toContain('data-part="decision/applied"');
    expect(sheet(KONG, "King Kong")).toContain(words("applied", { title: "Heat" }));
  });

  it("tells nothing more of a choice another one replaced since", () => {
    choose(HEAT, 244, "King Kong");
    lands("identified");
    serves(decision(30, 603, "The Matrix"));
    expect(sheet(HEAT, "Heat")).toContain('data-part="decision/none"');
  });
});

it("says a correction made on another device is under way, then refused", () => {
  serves(decision(10, 244, "King Kong", { heldAs: { provider: "tmdb", id: 949 }, applying: true }));
  expect(sheet(HEAT, "Heat")).toContain(words("applying"));
  expect(sheet(HEAT, "Heat")).not.toContain(words("notApplied"));
  serves(decision(10, 244, "King Kong", { heldAs: { provider: "tmdb", id: 949 } }));
  expect(sheet(HEAT, "Heat")).toContain(words("notApplied"));
});
