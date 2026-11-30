// A folder Plex shows no item for is served as the contract says, and answered as the server answers.
//
// WHAT MAKES THIS NON-VACUOUS. The match is posed with `ids` null, the shape the server serves: read
// as a match that disagrees with nothing, it was dropped and the card left « À traiter » in silence.
import { beforeEach, describe, expect, it } from "vitest";
import { routes } from "./handlers";
import { posePlexNotFound } from "./handlers/plex-question";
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
    expect(ask("plex-match", { outcome: "correct", identity: { title: FOLDER } }).status).toBe(409);
    expect(todoCard().plexMatch).toEqual(NOT_FOUND);
  });

  it("accepts a new check, and keeps the card blocked until it passes", () => {
    expect(ask("requeue").status).toBe(200);
    expect(todoCard().plexMatch).toEqual(NOT_FOUND);
    expect(todoCard().ladder.at(-1)).toMatchObject({ rung: "verified", state: "blocked" });
  });
});
