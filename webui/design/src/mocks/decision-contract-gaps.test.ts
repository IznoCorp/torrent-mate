// The decisions' contract gaps (row 141): a pending decision's own address, the journey a decision
// opens, and the route a resolve was reached by.
//
// WHAT MAKES THIS NON-VACUOUS. Every decision is read over the route the interface asks, and each verb
// is addressed by the `id` that answer SERVES, never by one composed here; the journey a decision names
// is held against the one its folder's card serves, and read back through `readJourney`. A resolve's
// route is read off the settled decision the next read answers, not off the verb's reply.
import { beforeEach, describe, expect, it } from "vitest";
import contract from "../../../../contract/openapi.json";
import { routes } from "./handlers";
import { resolve, settled } from "./router";
import { resetMockState } from "./state";

type Answer = { status: number; payload: any };
type Row = Record<string, any>;

const SCHEMAS = (contract as any).components.schemas;
const PATHS = (contract as any).paths;
const WORLDS: Record<string, string>[] = [{}, { scenario: "loaded" }];
const FURIOUS_FOLDER = "Furious.S01E01.MULTi.1080p.WEB-DL";
const BACKROOMS = "Backrooms.2026.MULTi.2160p.WEB-DL";
const SWAT = "S.W.A.T.";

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

/** The address of one decision's verb, by the id the decision serves. */
const verbOf = (decision: Row, verb: string): string => `/decisions/${encodeURIComponent(decision.id)}/${verb}`;

/** The pending decision served on a folder. */
function pendingOn(folder: string): Row {
  const found = decisions().pending.find((one) => one.folder === folder);
  if (found === undefined) throw new Error(`no pending decision on ${folder}`);
  return found;
}

/** Every card the queue and the staging answer, in both worlds. */
function everyCard(): Row[] {
  return WORLDS.flatMap((world) => {
    const queue = call("GET", "/acquisition/to-handle", world).payload;
    const staging = call("GET", "/staging/media", world).payload;
    return [
      ...queue.takeable, ...queue.blocked, ...queue.inFlight, ...queue.arrivals,
      ...staging.stuck, ...staging.moving, ...staging.settled,
    ] as Row[];
  });
}

beforeEach(() => resetMockState());

describe("a pending decision is addressed by its own id (row 141, gap 1)", () => {
  it("is declared on the contract, required, as a settled decision's is", () => {
    expect(SCHEMAS.PendingDecision.required).toContain("id");
    expect(SCHEMAS.PendingDecision.properties.id.type).toBe("string");
  });

  it("is served on every pending decision, one per decision", () => {
    const { pending } = decisions();
    expect(pending.length).toBeGreaterThan(1);
    for (const decision of pending) expect(typeof decision.id, decision.folder).toBe("string");
    expect(new Set(pending.map((one) => one.id)).size).toBe(pending.length);
  });

  it("resolves, dismisses and searches the decision that id names", () => {
    const [first, second] = decisions().pending;
    const found = call("POST", verbOf(first, "search"), {}, { query: "" });
    expect(found.status).toBe(200);
    expect(found.payload).toEqual(first.candidates);

    const pick = { provider: first.candidates[0].provider, providerId: first.candidates[0].id };
    expect(call("POST", verbOf(first, "resolve"), {}, pick).payload).toEqual({ state: "resolved", queued: false });
    expect(call("POST", verbOf(second, "dismiss")).payload).toEqual({ state: "dismissed" });

    const after = decisions();
    expect(after.pending.map((one) => one.id)).not.toContain(first.id);
    expect(after.pending.map((one) => one.id)).not.toContain(second.id);
    expect(after.settled.find((one) => one.id === first.id)?.state).toBe("resolved");
    expect(after.settled.find((one) => one.id === second.id)?.state).toBe("dismissed");
  });

  it("keeps its id once settled, the one « Corriger » and the inverse address", () => {
    const pending = pendingOn(SWAT);
    const pick = { provider: pending.candidates[0].provider, providerId: pending.candidates[0].id };
    call("POST", verbOf(pending, "resolve"), {}, pick);
    expect(decisions().settled.find((one) => one.folder === SWAT)?.id).toBe(pending.id);
    expect(call("POST", verbOf(pending, "unresolve")).status).toBe(200);
  });

  it("refuses an id no decision has as an invalid request, as the server does", () => {
    for (const verb of ["resolve", "dismiss", "search"]) {
      const answer = call("POST", `/decisions/no-such-decision/${verb}`, {},
        verb === "search" ? { query: "" } : { provider: "tmdb", providerId: 1 });
      expect(answer.status, verb).toBe(400);
      expect(answer.payload.code, verb).toBe("request.invalid");
    }
  });
});

// REGRESSION (review of torrent-mate#997, finding 2): a settled decision keeps its id, so a stale
// pending id (a double tap, another session settling first) is refused as the server refuses it.
describe("a settled decision's id, asked to settle again", () => {
  it("is refused 409 `decision.not_pending` by a resolve and a dismiss while its medium is staged", () => {
    const staged = decisions().settled.find((one) => one.state === "resolved" && one.mediaId !== null) as Row;
    const pick = { provider: "tmdb", providerId: 334 };

    for (const verb of ["resolve", "dismiss"]) {
      const answer = call("POST", verbOf(staged, verb), {}, pick);
      expect(answer.status, verb).toBe(409);
      expect(answer.payload.code, verb).toBe("decision.not_pending");
    }
    expect(decisions().settled.find((one) => one.id === staged.id)?.choice).toEqual(staged.choice);
  });

  it("takes the choice that corrects a filed medium, in the one request", () => {
    const filed = decisions().settled.find((one) => one.state === "resolved" && one.mediaId === null) as Row;

    const answer = call("POST", verbOf(filed, "resolve"), {}, { provider: "tmdb", providerId: 334, title: "Magnolia" });

    expect(answer.status).toBe(200);
    const after = decisions();
    expect(after.pending.some((one) => one.id === filed.id)).toBe(false);
    expect(after.settled.find((one) => one.id === filed.id)?.choice).toMatchObject({ provider: "tmdb", id: 334 });
  });

  it("is still searched, as the server searches any decision it has", () => {
    const pending = pendingOn(SWAT);
    call("POST", verbOf(pending, "dismiss"));

    const found = call("POST", verbOf(pending, "search"), {}, { query: "" });

    expect(found.status).toBe(200);
    expect(found.payload).toEqual(pending.candidates);
  });
});

describe("a decision names the journey its folder's tunnel is (row 141, gap 2)", () => {
  it("is declared required and nullable on a pending and a settled decision", () => {
    for (const name of ["PendingDecision", "SettledDecision"]) {
      expect(SCHEMAS[name].required, name).toContain("journeyId");
      expect(SCHEMAS[name].properties.journeyId.type, name).toEqual(["string", "null"]);
    }
  });

  it("is served on every decision, the one its folder's card serves", () => {
    const { pending, settled: done } = decisions();
    for (const decision of [...pending, ...done]) expect(decision, decision.folder).toHaveProperty("journeyId");
    const cards = everyCard();
    const journeyOf = (title: string) => cards.find((card) => card.title === title && card.journeyId !== null)?.journeyId;
    expect(pendingOn(BACKROOMS).journeyId).toBe(journeyOf(BACKROOMS));
    expect(pendingOn(BACKROOMS).journeyId).toEqual(expect.any(String));
    const furious = done.find((one) => one.folder === FURIOUS_FOLDER);
    expect(furious?.journeyId).toBe(journeyOf("Furious"));
    expect(furious?.journeyId).toEqual(expect.any(String));
  });

  it("is null where no tunnel carries the folder", () => {
    expect(decisions().settled.find((one) => one.folder === "The Hawk")?.journeyId).toBeNull();
  });

  it("opens the journey `readJourney` answers, its ladder whole", () => {
    const furious = decisions().settled.find((one) => one.folder === FURIOUS_FOLDER)!;
    const journey = call("GET", `/acquisition/journeys/${encodeURIComponent(furious.journeyId)}`);
    expect(journey.status).toBe(200);
    expect(journey.payload.length).toBeGreaterThan(0);
  });
});

describe("a resolve says the route its candidate was reached by (row 141, gap 3)", () => {
  it("is declared on `resolveDecision`'s body, a `DecisionRoute`, optional", () => {
    const body = PATHS["/decisions/{decisionId}/resolve"].post.requestBody.content["application/json"].schema;
    expect(body.properties.via).toEqual({ $ref: "#/components/schemas/DecisionRoute" });
    expect(body.required).not.toContain("via");
  });

  it("settles a candidate a search found as `search_override`", () => {
    const pending = pendingOn(SWAT);
    const [found] = call("POST", verbOf(pending, "search"), {}, { query: pending.candidates[0].title }).payload;
    call("POST", verbOf(pending, "resolve"), {}, { provider: found.provider, providerId: found.id, via: "search_override" });
    const choice = decisions().settled.find((one) => one.id === pending.id)?.choice;
    expect(choice).toMatchObject({ provider: found.provider, id: found.id, via: "search_override" });
  });

  it("settles a candidate offered, sent without a route, as `pick`", () => {
    const pending = pendingOn(SWAT);
    const offered = pending.candidates[0];
    call("POST", verbOf(pending, "resolve"), {}, { provider: offered.provider, providerId: offered.id });
    expect(decisions().settled.find((one) => one.id === pending.id)?.choice?.via).toBe("pick");
  });

  it("refuses a route the contract does not name", () => {
    const pending = pendingOn(SWAT);
    const offered = pending.candidates[0];
    const answer = call("POST", verbOf(pending, "resolve"), {},
      { provider: offered.provider, providerId: offered.id, via: "guess" });
    expect(answer.status).toBe(400);
    expect(decisions().pending.map((one) => one.id)).toContain(pending.id);
  });
});
