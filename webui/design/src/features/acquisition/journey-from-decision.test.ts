// The journey sheet opened on a medium no card serves reads its ladder by the journey its decision
// names (row 101, row 141) — addressed by that journey's id since served-state P2 (`ladder:<id>`).
//
// WHAT MAKES THIS NON-VACUOUS. Every read goes to the mock layer's own routes — the queue, the staging,
// the decisions and `readJourney` — over the seeded world, never a cache filled by hand; the sheet's
// stages are read by the journey panel's own registered need. The subjects are decisions' folders no
// card is titled or keyed by, so before a decision carried its `journeyId` the sheet drew no rung.
import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { routes } from "../../mocks/handlers";
import { resolve, settled } from "../../mocks/router";
import { mockState, resetMockState } from "../../mocks/state";

/**
 * Answers one read from the mock layer's routes, as the interface's fetch would.
 *
 * @param path The address, under `/api/v1`.
 * @param query The query, if any.
 * @returns The answer's body.
 * @throws The refusal's body when the layer refuses.
 */
function answered(path: string, query?: URLSearchParams): unknown {
  const local = path.replace(/^\/api\/v1/, "");
  const found = resolve(routes(), "GET", local);
  if (found === null) throw new Error(`no route GET ${local}`);
  const answer = found.route.handle({ path: local, parameters: found.parameters, query: query ?? new URLSearchParams(), body: undefined });
  const { status, payload } = settled(200, answer as never);
  if (status >= 400) throw payload;
  return payload;
}

vi.mock("../../lib/query-client", async (original) => ({
  ...(await original<typeof import("../../lib/query-client")>()),
  read: async (path: string, query?: URLSearchParams) => answered(path, query),
}));
vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: { show: () => undefined }, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }), touch: () => undefined },
}));

const { installQueueActions, servedCardWhere } = await import("../../lib/queue");
const { needsFor, producerFor } = await import("../../ui/panel/contract");
const { DECISIONS_QUERY } = await import("./decision-queries");
await import("./panel-journey");
await import("./panel-follow");

type Decision = { folder: string; title: string; journeyId: string | null; choice?: { title: string; provider: string; id: number } };

const FURIOUS_FOLDER = "Furious.S01E01.MULTi.1080p.WEB-DL";
const ALABAMA_FOLDER = "The.Alabama.Solution.2025.1080p";
const UNCARRIED = "Obsession (2026)";
// A pending decision whose card stands in the loaded world only: the default world serves none.
const BACKROOMS_FOLDER = "Backrooms.2026.MULTi.2160p.WEB-DL";
// Settled decisions whose titles name no card: the Médiathèque opens a medium by its title.
const TOP_CHEF_FOLDER = "Top Chef Le Concours Parallèle (2026)"; // french-ok: a seeded media folder name
const PAN_AM_FOLDER = "The Bombing of Pan Am 103";

/**
 * The stages the journey sheet reads for a subject, by its own registered need.
 *
 * @param subject The id the sheet is addressed by.
 * @returns The stages.
 */
async function sheetStages(subject: string): Promise<unknown[]> {
  const need = needsFor("ladder", subject).find((one) => one.queryKey[0] === "/api/v1/acquisition/journeys");
  if (need === undefined) throw new Error("the journey sheet declares no stages read");
  return (await need.queryFn()) as unknown[];
}

/** The decision the layer serves on a folder, in either list. */
function decisionOn(folder: string): Decision {
  const { pending, settled: done } = answered("/api/v1/decisions/") as { pending: Decision[]; settled: Decision[] };
  const found = [...pending, ...done].find((one) => one.folder === folder);
  if (found === undefined) throw new Error(`no decision on ${folder}`);
  return found;
}

beforeEach(() => {
  resetMockState();
  installQueueActions(new QueryClient());
});

describe("the journey sheet opened from a decision", () => {
  it.each([FURIOUS_FOLDER, ALABAMA_FOLDER])("draws the ladder of the journey the decision on %s names", async (folder) => {
    const { journeyId } = decisionOn(folder);
    expect(journeyId).toEqual(expect.any(String));
    const expected = answered(`/api/v1/acquisition/journeys/${encodeURIComponent(journeyId!)}`) as unknown[];

    const stages = await sheetStages(journeyId!);

    expect(stages.length).toBeGreaterThan(0);
    expect(stages).toEqual(expected);
  });

  // REGRESSION (review of torrent-mate#997, finding 3): the pending branch, and a medium opened by
  // its title, are read too.
  it.each([
    ["its folder", BACKROOMS_FOLDER, (one: Decision) => one.folder],
    ["its title", BACKROOMS_FOLDER, (one: Decision) => one.title],
  ])("draws the ladder of a pending decision's journey, opened by %s", async (_by, folder, subjectOf) => {
    // ITS TITLE NAMES NO CARD: the seed titles it as a default-world card is, so it is retitled here.
    mockState().pendingDecisions.find((one) => one.folder === folder)!.title = "Backrooms (2026)";
    const decision = decisionOn(folder);
    const subject = subjectOf(decision);
    expect(await servedCardWhere((card) => card.title === subject)).toBeUndefined();
    const expected = answered(`/api/v1/acquisition/journeys/${encodeURIComponent(decision.journeyId!)}`) as unknown[];

    const stages = await sheetStages(decision.journeyId!);

    expect(stages.length).toBeGreaterThan(0);
    expect(stages).toEqual(expected);
  });

  it.each([
    ["its title", TOP_CHEF_FOLDER, (one: Decision) => one.title],
    ["its choice's title", PAN_AM_FOLDER, (one: Decision) => one.choice!.title],
  ])("draws the ladder of a settled decision's journey, its medium opened by %s", async (_by, folder, subjectOf) => {
    const decision = decisionOn(folder);
    const subject = subjectOf(decision);
    expect(subject).not.toBe(folder);
    expect(await servedCardWhere((card) => card.title === subject)).toBeUndefined();
    const expected = answered(`/api/v1/acquisition/journeys/${encodeURIComponent(decision.journeyId!)}`) as unknown[];

    const stages = await sheetStages(decision.journeyId!);

    expect(stages.length).toBeGreaterThan(0);
    expect(stages).toEqual(expected);
  });

  it("draws no rung where no tunnel carries the decision's folder", async () => {
    expect(decisionOn(UNCARRIED).journeyId).toBeNull();
    // NO ID TO ADDRESS: an id no card and no decision serves draws no rung.
    expect(await sheetStages("no-such-journey")).toEqual([]);
  });
});

// A CORRECTION REFUSED leaves its folder the medium it was: « Voir la fiche » is that one's, never the choice's.
describe("« Voir la fiche » of a settled decision's journey no card serves", () => {
  it.each([
    ["the choice, once applied", undefined, (one: Decision) => ({ provider: one.choice!.provider, id: String(one.choice!.id) })],
    ["what its folder is still held as", { provider: "tmdb", id: 949 }, () => ({ provider: "tmdb", id: "949" })],
  ])("leads to %s", (_what, heldAs, expected) => {
    const answer = structuredClone(answered("/api/v1/decisions/")) as { settled: (Decision & { heldAs?: unknown })[] };
    const decision = answer.settled.find((one) => one.folder === TOP_CHEF_FOLDER)!;
    if (heldAs !== undefined) decision.heldAs = heldAs;
    const held = new QueryClient();
    held.setQueryData(DECISIONS_QUERY.queryKey, answer);
    const stages = needsFor("ladder", decision.journeyId!).find((one) => one.queryKey[0] === "/api/v1/acquisition/journeys")!;
    held.setQueryData(stages.queryKey as unknown[], []);

    const panel = JSON.stringify(producerFor("ladder")?.(decision.journeyId!, { held: (key) => held.getQueryData(key as unknown[]) }));

    const { provider, id } = expected(decision);
    expect(panel).toMatch(new RegExp(`"provider":"${provider}","provider-id":"${id}"`));
  });
});

/**
 * The journeys the medium panel of a title offers to open, its reads answered by its own registered needs.
 *
 * @param subject The title the medium panel is addressed by.
 * @returns The journey ids its acts target.
 */
async function journeysOffered(subject: string): Promise<string[]> {
  const held = new QueryClient();
  const needs = needsFor("media", subject);
  for (const need of needs) {
    try {
      held.setQueryData(need.queryKey as unknown[], await need.queryFn());
    } catch {
      // A READ THE MOCK LAYER REFUSES is a read the panel draws without.
    }
  }
  // AND ITS MEMBERSHIP, which the server answers for any identity and the mock layer for its own rows alone.
  const membership = needs.find((need) => need.queryKey[0] === "/api/v1/library/membership");
  if (membership !== undefined && held.getQueryData(membership.queryKey as unknown[]) === undefined) {
    held.setQueryData(membership.queryKey as unknown[], { inLibrary: false, rows: 0 });
  }
  // THE SHEET OF A MEDIUM NAMED BY ITS IDS, which the library's own screens hold before its panel is tapped.
  const named = /^(show|movie):(tvdb|tmdb):(.+)$/.exec(subject);
  const sheet = needs.find((need) => need.queryKey[0] === "/api/v1/media");
  if (named !== null && sheet !== undefined && !held.getQueryData(sheet.queryKey as unknown[])) {
    held.setQueryData(sheet.queryKey as unknown[], { title: "An Invented Title", ids: { [named[2]]: named[3] } });
  }
  const panel = producerFor("media")?.(subject, { held: (key) => held.getQueryData(key as unknown[]) });
  const found: string[] = [];
  const walk = (node: unknown): void => {
    if (Array.isArray(node)) node.forEach(walk);
    else if (node !== null && typeof node === "object") {
      const journey = (node as { target?: { journey?: string } }).target?.journey;
      if (journey !== undefined) found.push(journey);
      Object.values(node).forEach(walk);
    }
  };
  walk(panel);
  return found;
}

// THE DECISION → JOURNEY RESOLUTION ITSELF (rows 101/141, review of torrent-mate#1416, finding 7): a medium
// no card serves, leads to the journey its decision names — by the pending decision's folder, or the settled
// decision whose choice is the medium's identity. A title names no decision: two media may share it.
describe("the medium panel of a decision's medium, no card serving it", () => {
  it.each([
    ["its pending decision's folder", BACKROOMS_FOLDER, (one: Decision) => one.folder],
    ["its settled decision's identity", TOP_CHEF_FOLDER, (one: Decision) => `${(one as Decision & { kind: string }).kind}:${one.choice!.provider}:${one.choice!.id}`],
    ["its other settled decision's identity", PAN_AM_FOLDER, (one: Decision) => `${(one as Decision & { kind: string }).kind}:${one.choice!.provider}:${one.choice!.id}`],
  ])("leads to the decision's journey, opened by %s", async (_by, folder, subjectOf) => {
    const pending = mockState().pendingDecisions.find((one) => one.folder === folder);
    if (pending !== undefined) pending.title = "Backrooms (2026)";
    const decision = decisionOn(folder);

    expect(await journeysOffered(subjectOf(decision))).toEqual([decision.journeyId]);
  });

  it("leads to none by a title alone, which another medium may bear", async () => {
    expect(await journeysOffered(decisionOn(TOP_CHEF_FOLDER).title)).toEqual([]);
  });

  it("leads to no journey where no tunnel carries the decision's folder", async () => {
    expect(await journeysOffered(UNCARRIED)).toEqual([]);
  });
});
