// What one account settles or joins, read by the other: the layer keeps one record, as the server does.
//
// WHAT MAKES THIS NON-VACUOUS. Two accounts act on the same layer in turn: a closure marked seen by one must leave the
// other's queue and be told whose act it was; a mere reader is refused; a follow joined by both pauses only once both
// paused, and stays for the one who does not leave.
import { beforeEach, describe, expect, it } from "vitest";
import { routes } from "./handlers";
import { resolve, settled } from "./router";
import { identityDials } from "./identity";
import { mockState, resetMockState } from "./state";
import { keyOfMedium } from "./follow-key";
import type { Right } from "../lib/rights";

type Method = "GET" | "POST" | "PUT" | "DELETE";

/** The seeded accounts: the owner, who pilots everything; Léa of the household; Jules, who only reads theirs here. */
type Who = { id: string; name: string };
const ADMIN: Who = { id: "camille", name: "camille" };
const LAURA: Who = { id: "household-member", name: "Léa" };
const READER: Who = { id: "local-account", name: "Jules" };
const SEES_OTHERS: Right[] = ["acquisition.request", "acquisition.follow", "acquisition.todo.view", "acquisition.pilot.own",
  "acquisition.pause.own", "acquisition.see.others"];
const FILM = { title: "An Invented Film", kind: "movie", provider: "tmdb", providerId: 990001 };
const FOLLOW = `/acquisition/followed/${encodeURIComponent(keyOfMedium({ kind: "movie", ids: { tmdb: 990001 } } as never) as string)}`;

/** Calls the layer as an account, and reads the answer as the wire carries it. */
function call(as: Who, method: Method, path: string, body?: unknown): { status: number; payload: any } {
  identityDials.setIdentity(as.id);
  const found = resolve(routes(), method, path);
  if (found === null) throw new Error(`no route ${method} ${path}`);
  return settled(200, found.route.handle({ path, parameters: found.parameters, query: new URLSearchParams(), body: body as never }) as never) as never;
}

beforeEach(() => {
  resetMockState();
  for (const role of ["household", "requester"]) identityDials.setRoleRights(role, SEES_OTHERS);
});

describe("a closed journey marked seen", () => {
  const queueOf = (as: Who) => call(as, "GET", "/acquisition/to-handle").payload;
  const closedIn = (as: Who, list: string) => queueOf(as)[list].filter((card: any) => card.title === FILM.title);

  beforeEach(() => {
    call(LAURA, "POST", "/acquisition/followed", FILM);
    mockState().blocked = [{ title: FILM.title, kind: "movie", ids: { tmdb: 990001 }, season: null, episode: null,
      closure: { reason: "torrent_removed", at: 1, winner: null } } as never, ...mockState().blocked];
  });

  it.each([["the Admin settles hers", ADMIN], ["she settles her own", LAURA]])("is settled for both when %s", (_name, actor) => {
    const [card] = closedIn(actor, "blocked");
    expect(call(actor, "POST", `/acquisition/journeys/${card.journeyId}/closure/seen`).status).toBe(200);
    // A SECOND TAP, by the other: done, and the first stays who marked it.
    const other = actor === ADMIN ? LAURA : ADMIN;
    expect(call(other, "POST", `/acquisition/journeys/${card.journeyId}/closure/seen`).status).toBe(200);
    for (const reader of [ADMIN, LAURA]) {
      expect(closedIn(reader, "blocked")).toEqual([]);
      expect(closedIn(reader, "closed")[0].closure.seenBy).toEqual({ id: actor.id, name: actor.name });
    }
  });

  it("is refused to an account that only reads it", () => {
    const [card] = closedIn(ADMIN, "blocked");
    expect(call(READER, "POST", `/acquisition/journeys/${card.journeyId}/closure/seen`).status).toBe(403);
    expect(closedIn(LAURA, "blocked")).toHaveLength(1);
  });
});

describe.each([["the Admin joins hers", LAURA, ADMIN], ["she joins his", ADMIN, LAURA]])("one follow, when %s", (_name, first, second) => {
  const read = (as: Who) => call(as, "GET", "/acquisition/followed").payload.find((one: any) => one.title === FILM.title);
  const pause = (as: Who, paused: boolean) => call(as, "PUT", `${FOLLOW}/pause`, { paused }).payload;

  it("goes on until both paused it, again once one resumes, and stays for the one who does not leave", () => {
    call(first, "POST", "/acquisition/followed", FILM);
    expect(call(second, "POST", "/acquisition/followed", FILM).payload.requesters.map((one: any) => one.id)).toEqual([first.id, second.id]);
    expect(pause(first, true)).toMatchObject({ paused: false, keptGoingBy: [{ id: second.id, name: second.name }] });
    expect(pause(second, true)).toMatchObject({ paused: true, status: "disabled" });
    expect(pause(first, false)).toMatchObject({ paused: false });
    expect(call(first, "DELETE", FOLLOW).status).toBe(200);
    expect(read(second).requesters.map((one: any) => one.id)).toEqual([second.id]);
    expect(call(first, "DELETE", FOLLOW)).toMatchObject({ status: 403 });
  });
});
