// The layer serves a decision the same staged medium as its folder's card, and its staging verbs find
// the decision by that id.
//
// WHAT MAKES THIS NON-VACUOUS. Both answers are read over the routes the interface asks, and held
// against each other; the engine's « Furious » decision names a folder its card is not titled by, so
// its `mediaId` differs from its folder, and the folder sent in its place is refused.
import { beforeEach, describe, expect, it } from "vitest";
import contract from "../../../../contract/openapi.json";
import { routes } from "./handlers";
import { resolve, settled } from "./router";
import { mockState, resetMockState } from "./state";

type Answer = { status: number; payload: any };
type Row = Record<string, any>;

const SCHEMAS = (contract as any).components.schemas;
const WORLDS: Record<string, string>[] = [{}, { scenario: "loaded" }];
const FURIOUS_FOLDER = "Furious.S01E01.MULTi.1080p.WEB-DL";
const BACKROOMS = "Backrooms.2026.MULTi.2160p.WEB-DL";

/**
 * Calls one operation as the interface would.
 *
 * @param method The method.
 * @param path The path, its identifier already encoded.
 * @param query The query, if any.
 * @param body The request body, if any.
 * @returns The answer.
 */
function call(method: string, path: string, query: Record<string, string> = {}, body?: unknown): Answer {
  const found = resolve(routes(), method, path);
  if (found === null) throw new Error(`no route ${method} ${path}`);
  const answer = found.route.handle({ path, parameters: found.parameters, query: new URLSearchParams(query), body });
  return settled(200, answer as never) as Answer;
}

/** Both lists of decisions, as served. */
const decisions = (): { pending: Row[]; settled: Row[] } => call("GET", "/decisions/").payload;

/** The decision served on a folder, in either list. */
function decisionOn(folder: string): Row {
  const { pending, settled: done } = decisions();
  const found = [...pending, ...done].find((one) => one.folder === folder);
  if (found === undefined) throw new Error(`no decision on ${folder}`);
  return found;
}

/** The staged cards of both worlds: the staging's three lists, and the queue's blocked folders. */
function stagedCards(): Row[] {
  return WORLDS.flatMap((world) => {
    const staging = call("GET", "/staging/media", world).payload;
    const queue = call("GET", "/acquisition/to-handle", world).payload;
    return [...staging.stuck, ...staging.moving, ...staging.settled, ...queue.blocked] as Row[];
  });
}

/** The `mediaId` the staged card of a title serves. */
function cardMedium(title: string): string {
  const card = stagedCards().find((one) => one.title === title && one.mediaId !== null);
  if (card === undefined) throw new Error(`no staged card titled ${title}`);
  return card.mediaId;
}

beforeEach(() => resetMockState());

describe("a decision names the staged medium its folder's card names", () => {
  it("is declared required and nullable on a pending and a settled decision", () => {
    for (const name of ["PendingDecision", "SettledDecision"]) {
      expect(SCHEMAS[name].required, name).toContain("mediaId");
      expect(SCHEMAS[name].properties.mediaId.type, name).toEqual(["string", "null"]);
    }
  });

  it("is served on every decision, a staged folder's as its card serves it", () => {
    const { pending, settled: done } = decisions();
    expect(pending.length).toBeGreaterThan(0);
    for (const decision of [...pending, ...done]) expect(decision, decision.folder).toHaveProperty("mediaId");
    expect(decisionOn(BACKROOMS).mediaId).toBe(cardMedium(BACKROOMS));
    expect(decisionOn(FURIOUS_FOLDER).mediaId).toBe(cardMedium("Furious"));
    expect(decisionOn(FURIOUS_FOLDER).mediaId).not.toBe(FURIOUS_FOLDER);
  });

  it("is read off the folder its card is staged in, never off the card's title", () => {
    // A FOLDER NAMED AS THE CARD IS TITLED is not the card's: « Furious » is staged in its release's folder.
    const pending = mockState().pendingDecisions;
    pending.push({ ...pending[0], folder: "Furious", title: "Furious" });
    expect(decisionOn("Furious").mediaId).toBeNull();
    expect(decisionOn(FURIOUS_FOLDER).mediaId).toBe(cardMedium("Furious"));
  });

  it("is null where no staged folder backs the decision", () => {
    expect(decisionOn("The Hawk").mediaId).toBeNull();
  });

  it("is null once the folder left the staging area", () => {
    const [{ name: destination }] = call("GET", "/staging/destinations").payload;
    const medium = decisionOn(BACKROOMS).mediaId;
    call("POST", `/staging/media/${encodeURIComponent(medium)}/reclassify`, {}, { destination });
    expect(decisionOn(BACKROOMS).mediaId).toBeNull();
  });

  it("enqueues the engine's identification by that id, never by its folder", () => {
    const medium = decisionOn(FURIOUS_FOLDER).mediaId;
    expect(call("POST", `/staging/media/${encodeURIComponent(FURIOUS_FOLDER)}/enqueue`).status).toBe(404);
    const enqueued = call("POST", `/staging/media/${encodeURIComponent(medium)}/enqueue`);
    expect(enqueued.payload).toMatchObject({ ok: true, decisionId: FURIOUS_FOLDER });
    expect(decisions().pending.find((one) => one.folder === FURIOUS_FOLDER)?.mediaId).toBe(medium);
  });

  it("settles the waiting decision a pick continues by that id", () => {
    const medium = decisionOn(FURIOUS_FOLDER).mediaId;
    call("POST", `/staging/media/${encodeURIComponent(medium)}/enqueue`);
    const choice = decisions().pending.find((one) => one.folder === FURIOUS_FOLDER)?.candidates[0].title;
    const continued = call("POST", `/staging/media/${encodeURIComponent(medium)}/continue`, {}, { outcome: "resolved", choice });
    expect(continued.payload.ok).toBe(true);
    expect(decisions().pending.map((one) => one.folder)).not.toContain(FURIOUS_FOLDER);
  });
});
