// A folder Plex shows no item for is served as the contract says, and answered as the server answers.
//
// WHAT MAKES THIS NON-VACUOUS. The match is posed with `ids` null, the shape the server serves: read
// as a match that disagrees with nothing, it was dropped and the card left « À traiter » in silence.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { routes } from "./handlers";
import { poseDisagreement, posePlexNotFound } from "./handlers/plex-question";
import { resolve, settled } from "./router";
import { resetMockState } from "./state";
import { todoCards } from "../lib/arrival-slots";

type Answer = { status: number; payload: any };

const FOLDER = "Star Trek: Strange New Worlds (2022)";
const HELD = "Star Trek: Strange New Worlds";
const NOT_FOUND = { title: HELD, found: false, ids: null };

/**
 * Calls one operation as the interface would.
 *
 * @param method The method.
 * @param path The path, its identifier already encoded.
 * @param body The request body, if any.
 * @returns The answer.
 */
function call(method: string, path: string, body?: unknown): Answer {
  const found = resolve(routes(), method, path);
  if (found === null) throw new Error(`no route ${method} ${path}`);
  const answer = found.route.handle({ path, parameters: found.parameters, query: new URLSearchParams(), body });
  return settled(200, answer as never) as Answer;
}

/** The posed folder's card in « À traiter », as the queue serves it. */
function todoCard(): any {
  return todoCards(call("GET", "/acquisition/to-handle").payload).find((card) => card.title === FOLDER);
}

/** Asks one journey operation of the posed card, by the key it serves. */
function ask(verb: string, body?: unknown): Answer {
  return call("POST", `/acquisition/journeys/${encodeURIComponent(todoCard().journeyId)}/${verb}`, body);
}

beforeEach(() => {
  resetMockState();
  posePlexNotFound(FOLDER, HELD);
});

describe("a folder Plex shows no item for", () => {
  it("is served with `found` false, blocked in « À traiter » on its Plex check", () => {
    const staged = call("GET", "/staging/media").payload.settled.find((card: any) => card.title === FOLDER);
    expect(staged.plexMatch).toEqual(NOT_FOUND);
    expect(todoCard().plexMatch).toEqual(NOT_FOUND);
    expect(todoCard().ladder.at(-1)).toMatchObject({ rung: "verified", state: "blocked", reason: "plex_match" });
  });

  it("refuses a confirmation: there is nothing to confirm", () => {
    expect(ask("plex-match", { outcome: "confirm" }).status).toBe(409);
    expect(todoCard().plexMatch).toEqual(NOT_FOUND);
  });

  it("refuses a correction while Plex still shows no item", () => {
    const identity = { title: FOLDER, ids: todoCard().ids };
    expect(ask("plex-match", { outcome: "correct", identity }).status).toBe(409);
    expect(todoCard().plexMatch).toEqual(NOT_FOUND);
  });

  it("accepts a new check, which asks nothing while it lasts, then asks again", () => {
    vi.useFakeTimers({ now: 1_000_000 });
    expect(ask("requeue").status).toBe(200);
    expect(todoCard()).toBeUndefined();
    const checked = call("GET", "/acquisition/to-handle").payload.arrivals.find((card: any) => card.title === FOLDER);
    expect(checked).toMatchObject({ plexCheck: { since: 1_000, until: 1_105 } });
    expect(checked).not.toHaveProperty("plexMatch");
    expect(checked.ladder.at(-1)).toMatchObject({ rung: "verified", state: "waiting" });

    vi.advanceTimersByTime(106_000);
    expect(todoCard().plexMatch).toEqual(NOT_FOUND);
    vi.useRealTimers();
  });
});

describe("a folder whose item Plex recognised as nothing", () => {
  it("refuses a confirmation, and takes the correction its item can receive", () => {
    resetMockState();
    poseDisagreement(FOLDER, { title: HELD, recognised: false, ids: null });
    const identity = { title: FOLDER, ids: todoCard().ids };

    expect(ask("plex-match", { outcome: "confirm" }).status).toBe(409);
    expect(ask("plex-match", { outcome: "correct", identity }).status).toBe(200);
  });
});

describe("abandoning the journey of a folder Plex never shows", () => {
  /** The posed folder among what the staging read answers, in any of its lists. */
  const listed = () => Object.values(call("GET", "/staging/media").payload as Record<string, any[]>)
    .flat().filter((card) => card.title === FOLDER);

  it("closes the journey: its card leaves « À traiter » and nothing is quarantined", () => {
    const journey = todoCard().journeyId;

    const answer = call("POST", `/acquisition/journeys/${encodeURIComponent(journey)}/abandon`);

    expect(answer).toMatchObject({ status: 200, payload: { ok: true } });
    expect(answer.payload).not.toHaveProperty("quarantine_path");
    expect(todoCard()).toBeUndefined();
    expect(listed()).toEqual([]);
  });

  it("leaves the follows as they are", () => {
    const follows = () => call("GET", "/acquisition/followed").payload;
    const before = structuredClone(follows());

    ask("abandon");

    expect(follows()).toEqual(before);
  });

  it("refuses a journey asked a second time, once it has ended", () => {
    const address = `/acquisition/journeys/${encodeURIComponent(todoCard().journeyId)}/abandon`;
    call("POST", address);

    expect(call("POST", address).status).toBe(409);
  });

  it("refuses a journey whose medium is not filed, and keeps its card", () => {
    resetMockState();
    const unfiled = todoCards(call("GET", "/acquisition/to-handle").payload)
      .find((card) => card.journeyId != null && card.plexMatch === undefined) as any;

    const answer = call("POST", `/acquisition/journeys/${encodeURIComponent(unfiled.journeyId)}/abandon`);

    expect(answer.status).toBe(409);
    expect(todoCards(call("GET", "/acquisition/to-handle").payload).map((card) => card.title))
      .toContain(unfiled.title);
  });

  it("refuses an address that is no journey's key", () => {
    expect(call("POST", `/acquisition/journeys/${encodeURIComponent(FOLDER)}/abandon`).status).toBe(400);
  });
});

describe("an answer to a match that is being checked again", () => {
  it("waits for the check's end, then is given", () => {
    vi.useFakeTimers({ now: 1_000_000 });
    resetMockState();
    poseDisagreement(FOLDER, { title: "Star Trek: Discovery", found: true, ids: { tvdb: 328711 } });
    const { journeyId } = todoCard();
    const confirm = () => call("POST", `/acquisition/journeys/${encodeURIComponent(journeyId)}/plex-match`, { outcome: "confirm" });
    expect(ask("requeue").status).toBe(200);

    const answer = confirm();

    expect(answer.status).toBe(202);
    const acts = () => call("GET", "/acts").payload.acts;
    expect(acts()).toMatchObject([{ uid: answer.payload.act, verb: "confirm_plex", state: "queued", waitReason: "items_held", journeyId }]);
    vi.setSystemTime(1_000_000 + 200_000);
    expect(acts()).toMatchObject([{ verb: "confirm_plex", state: "settled", outcome: "done" }]);
    expect(todoCard()).toBeUndefined();
    vi.useRealTimers();
  });
});
