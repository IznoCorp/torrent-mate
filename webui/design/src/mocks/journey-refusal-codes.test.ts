// The journey verbs refuse in the mock as the server refuses them: the same status, the same code.
//
// WHAT MAKES THIS NON-VACUOUS. Each refusal is read by its CODE, never by its status alone: a 409
// with no code would leave the interface's `refusals.journey.*` words unreachable, which is the gap
// this pins (review-994 #5).
import { beforeEach, describe, expect, it } from "vitest";
import { routes } from "./handlers";
import { posePlexNotFound } from "./handlers/plex-question";
import { resolve, settled } from "./router";
import { mockState, resetMockState } from "./state";
import { keyOfJourney } from "./held-card";
import { acquisitionKey } from "../lib/arrival-slots";
import { todoCards } from "../lib/arrival-slots";

type Answer = { status: number; payload: any };

const FOLDER = "Star Trek: Strange New Worlds (2022)";
const HELD = "Star Trek: Strange New Worlds";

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

/** Every card « À traiter » serves. */
function todo(): any[] {
  return todoCards(call("GET", "/acquisition/to-handle").payload);
}

/** The posed folder's card in « À traiter ». */
function posedCard(): any {
  return todo().find((card) => card.title === FOLDER);
}

/** A card a tunnel carries whose medium is not filed: no Plex check waits on it. */
function unfiledCard(): any {
  return todo().find((card) => card.journeyId != null && card.plexMatch === undefined);
}

/**
 * Asks one journey operation by the key a card serves.
 *
 * @param journeyId The card's journey key.
 * @param verb The operation's last path segment(s).
 * @param body The request body, if any.
 * @returns The answer.
 */
function ask(journeyId: string, verb: string, body?: unknown): Answer {
  return call("POST", `/acquisition/journeys/${encodeURIComponent(journeyId)}/${verb}`, body);
}

/** A card of « À traiter » whose film no source dates, posed on one a tunnel carries. */
function undatedCard(): any {
  const card = mockState().blocked.find((one) => acquisitionKey(one) === keyOfJourney(unfiledCard().journeyId)) as any;
  card.failedStep = "verify";
  card.failedReason = { code: "step.verify.blocked", params: { name: card.title, checks: ["nfo_valid"], missing: "year" } };
  return unfiledCard();
}

/** A refusal's status and code. */
function refusal(answer: Answer): [number, string | undefined] {
  return [answer.status, answer.payload?.code];
}

beforeEach(() => {
  resetMockState();
});

describe("abandonJourney's refusals", () => {
  it("answers journey.ended for a journey already abandoned", () => {
    posePlexNotFound(FOLDER, HELD);
    const journey = posedCard().journeyId;
    expect(ask(journey, "abandon").status).toBe(200);

    expect(refusal(ask(journey, "abandon"))).toEqual([409, "journey.ended"]);
  });

  it("answers journey.not_filed for a medium still in the staging", () => {
    expect(refusal(ask(unfiledCard().journeyId, "abandon"))).toEqual([409, "journey.not_filed"]);
  });

  it("is taken for a journey whose folder is not found, which leaves the queue", () => {
    const { journeyId } = unfiledCard();
    const card = () => mockState().blocked.find((one) => acquisitionKey(one) === keyOfJourney(journeyId));
    card()!.failedReason = { code: "step.folder_lost", params: { name: "Drift" } };

    expect(ask(journeyId, "abandon").status).toBe(200);
    expect(card()).toBeUndefined();
  });

  it("answers journey.not_filed for a journey running again whose medium is still in the staging", () => {
    const journey = unfiledCard().journeyId;
    expect(ask(journey, "rescrape").status).toBe(200);

    expect(refusal(ask(journey, "abandon"))).toEqual([409, "journey.not_filed"]);
  });
});

describe("resolvePlexMatch's refusals", () => {
  beforeEach(() => posePlexNotFound(FOLDER, HELD));

  it("answers journey.nothing_to_confirm for a confirmation of nothing found", () => {
    expect(refusal(ask(posedCard().journeyId, "plex-match", { outcome: "confirm" })))
      .toEqual([409, "journey.nothing_to_confirm"]);
  });

  it.each([
    ["no identity", undefined],
    ["an identity with no ids", { title: HELD }],
    ["an identity whose ids are all malformed", { title: HELD, ids: { tvdb: "abc", imdb: "603" } }],
  ])("answers request.invalid for a correction carrying %s", (_case, identity) => {
    const body = identity === undefined ? { outcome: "correct" } : { outcome: "correct", identity };

    expect(refusal(ask(posedCard().journeyId, "plex-match", body))).toEqual([400, "request.invalid"]);
  });
});

describe("dismissClosure's refusals", () => {
  it("answers journey.not_closed for a journey that is not closed", () => {
    expect(refusal(ask(unfiledCard().journeyId, "closure/seen"))).toEqual([409, "journey.not_closed"]);
  });
});

describe("the year of a film no source dates", () => {
  it("is taken, and corrected as long as the film is here", () => {
    const { journeyId } = undatedCard();
    const typed = () => mockState().blocked.find((one) => acquisitionKey(one) === keyOfJourney(journeyId))?.typedYear;

    expect(ask(journeyId, "year", { year: 1991 }).status).toBe(200);
    expect(typed()).toBe(1991);
    expect(ask(journeyId, "year", { year: 2019 }).status).toBe(200);
    expect(typed()).toBe(2019);
  });

  it.each([1887, 0, new Date().getUTCFullYear() + 2, "abcd", undefined])("is refused outside what a film can have: %s", (year) => {
    expect(refusal(ask(undatedCard().journeyId, "year", { year }))).toEqual([400, "request.invalid"]);
  });
});

describe("answerJourneyAudio", () => {
  /** A card of « À traiter » that asks about its audio, posed on one a tunnel carries. */
  function deafCard(request?: string): any {
    const card = mockState().blocked.find((one) => acquisitionKey(one) === keyOfJourney(unfiledCard().journeyId)) as any;
    card.failedStep = "verify";
    card.failedReason = { code: "step.verify.audio_missing", params: {
      name: card.title, release: "r", accepted: ["VF"], found: ["en"], episodes: [], ...(request ? { request } : {}),
    } };
    return unfiledCard();
  }

  it("takes each answer once, then waits on none", () => {
    for (const answer of ["keep", "replace"]) {
      resetMockState();
      const { journeyId } = deafCard();
      expect(ask(journeyId, "audio", { answer }).status).toBe(200);
      expect(refusal(ask(journeyId, "audio", { answer }))).toEqual([409, "journey.audio_not_awaited"]);
    }
  });

  it("names the search of the other release on the journey, and moves it on", () => {
    const { journeyId } = deafCard();
    ask(journeyId, "audio", { answer: "replace" });
    const ladder = call("GET", `/acquisition/journeys/${encodeURIComponent(journeyId)}`).payload;
    const [search] = ladder.flatMap((rung: any) => rung.blocks ?? []).flatMap((block: any) => block.search ?? []);
    expect(search).toEqual({ runUid: expect.any(String), refused: null });
    expect(mockState().searchRuns).toHaveProperty(search.runUid);
  });

  it("refuses another release for a closed request, and an answer that is none", () => {
    const { journeyId } = deafCard("closed");
    expect(refusal(ask(journeyId, "audio", { answer: "replace" }))).toEqual([409, "journey.audio_not_awaited"]);
    expect(refusal(ask(journeyId, "audio", { answer: "maybe" }))).toEqual([400, "request.invalid"]);
  });
});
