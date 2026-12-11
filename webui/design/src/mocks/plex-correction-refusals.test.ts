// A refused correction is answered by the mock as the server answers it: 409 with its cause's code,
// the match left to answer.
//
// THE HELD IDENTITY AND A FOLDER PLEX SHOWS NO ITEM FOR are read off the card; the four causes that
// are Plex's own state at the moment of the call are posed.
import { beforeEach, describe, expect, it } from "vitest";
import { routes } from "./handlers";
import { poseCorrectionRefusal, poseDisagreement, posePlexNotFound } from "./handlers/plex-question";
import { resolve, settled } from "./router";
import { resetMockState } from "./state";
import { todoCards } from "../lib/arrival-slots";

type Answer = { status: number; payload: any };

const FOLDER = "Star Trek: Strange New Worlds (2022)";
const HELD = "Star Trek: Strange New Worlds";
const ANOTHER = { title: "Star Trek: Discovery", ids: { tvdb: 328711, tmdb: 67198, imdb: "tt5171438" } };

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

/** Answers the posed card's Plex match. */
function answerMatch(body: unknown): Answer {
  return call("POST", `/acquisition/journeys/${encodeURIComponent(todoCard().journeyId)}/plex-match`, body);
}

/** A correction carrying the identity the card holds, as « Corriger » sends it. */
function correctToHeld(): Answer {
  return answerMatch({ outcome: "correct", identity: { title: FOLDER, ids: todoCard().ids } });
}

beforeEach(() => resetMockState());

describe("a refused correction", () => {
  it("naming another identity than the one held is `identity_not_held`", () => {
    poseDisagreement(FOLDER, ANOTHER);
    const answer = answerMatch({ outcome: "correct", identity: ANOTHER });
    expect([answer.status, answer.payload.code]).toEqual([409, "plex_correction.identity_not_held"]);
    expect(todoCard().plexMatch).toBeDefined();
  });

  it("on a folder Plex still shows no item for is `no_match`", () => {
    posePlexNotFound(FOLDER, HELD);
    const answer = correctToHeld();
    expect([answer.status, answer.payload.code]).toEqual([409, "plex_correction.no_match"]);
  });

  it.each([
    "plex_correction.plex_unreachable",
    "plex_correction.ambiguous",
    "plex_correction.no_candidate",
    "plex_correction.match_refused",
    "plex_correction.no_match",
  ] as const)("posed as %s answers it, and keeps the match to answer", (code) => {
    poseDisagreement(FOLDER, ANOTHER);
    poseCorrectionRefusal(code);
    const answer = correctToHeld();
    expect([answer.status, answer.payload.code]).toEqual([409, code]);
    expect(todoCard().plexMatch).toBeDefined();
  });

  it("is taken when nothing refuses it, and a reset forgets a posed cause", () => {
    poseDisagreement(FOLDER, ANOTHER);
    poseCorrectionRefusal("plex_correction.match_refused");
    resetMockState();
    poseDisagreement(FOLDER, ANOTHER);
    expect(correctToHeld().status).toBe(200);
  });

  it("posed does not refuse a confirmation, which asks Plex nothing", () => {
    poseDisagreement(FOLDER, ANOTHER);
    poseCorrectionRefusal("plex_correction.match_refused");
    expect(answerMatch({ outcome: "confirm" }).status).toBe(200);
  });

  it("of a confirmation on a folder with no item carries no correction's code", () => {
    posePlexNotFound(FOLDER, HELD);
    const answer = answerMatch({ outcome: "confirm" });
    expect([answer.status, answer.payload.code]).toEqual([409, "journey.nothing_to_confirm"]);
  });
});
