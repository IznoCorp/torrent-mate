// `askReplacement`, as the layer answers it.
//
// WHAT MAKES THIS NON-VACUOUS. Each leg posts the body the interface will send and reads the state
// the layer recorded, or the refusal's status AND code: a handler that acknowledged without writing
// the follow, one that wrote it without `replacing`, one that doubled the follow on a second ask, and
// one that accepted a show or a film the library does not hold all fail here.
import { beforeEach, describe, expect, it } from "vitest";
import SEARCH_RESULTS from "./seeds/search-results.json";
import ACCOUNTS from "./seeds/accounts.json";
import { routes } from "./handlers";
import { moveRequester, signedInId } from "./identity";
import { resolve, settled } from "./router";
import { mockState, resetMockState } from "./state";

const PATH = "/acquisition/replacements";
const HELD = SEARCH_RESULTS.results.find((result) => result.kind === "movie" && result.owned)!;
const NOT_HELD = SEARCH_RESULTS.results.find((result) => result.kind === "movie" && !result.owned)!;
const SHOW = SEARCH_RESULTS.results.find((result) => result.kind === "show")!;

/**
 * Asks a replacement the way the interface will, and reads the answer as the wire carries it.
 *
 * @param body The request body.
 * @returns The status and payload.
 */
function ask(body: Record<string, unknown>): { status: number; payload: any } {
  const found = resolve(routes(), "POST", PATH);
  if (found === null) throw new Error(`no route POST ${PATH}`);
  const answer = found.route.handle({ path: PATH, parameters: {}, query: new URLSearchParams(), body });
  return settled(200, answer as never) as { status: number; payload: any };
}

/**
 * The body for a seeded result, by its TMDB id.
 *
 * @param result The seeded result.
 * @returns The body.
 */
function bodyOf(result: { title: string; kind: string; year: number; ids: Record<string, unknown> }) {
  return { title: result.title, kind: result.kind, year: result.year, provider: "tmdb", providerId: Number(result.ids.tmdb) };
}

describe("asking the replacement of a film", () => {
  beforeEach(() => resetMockState());

  it("writes the film's follow, `replacing` raised, and « Suivis » reads it back", () => {
    const answer = ask(bodyOf(HELD));

    expect(answer.status).toBe(200);
    expect(answer.payload.replacing).toBe(true);
    const recorded = mockState().follows.filter((follow) => follow.title === HELD.title);
    expect(recorded.map((follow) => follow.replacing)).toEqual([true]);
  });

  it("takes a quality above the copy's, and refuses one that is not or a copy nothing says the quality of", () => {
    const quality = (HELD as { ownedCopy?: { quality?: string | null } }).ownedCopy?.quality;
    const refused = ask({ ...bodyOf(HELD), resolution: "720p" });
    expect(refused.payload.code).toBe(quality == null ? "replacement.quality_unknown" : "replacement.not_better");
    expect(mockState().follows.some((follow) => follow.title === HELD.title && follow.replacing)).toBe(false);
  });

  it("refuses a second ask 409 `replacement.already_asked`: one replacement at a time, still one follow", () => {
    ask(bodyOf(HELD));
    const again = ask(bodyOf(HELD));

    expect(again.status).toBe(409);
    expect(again.payload.code).toBe("replacement.already_asked");
    expect(mockState().follows.filter((follow) => follow.title === HELD.title)).toHaveLength(1);
  });

  it("joins the replacement another account asked, still one follow", () => {
    ask(bodyOf(HELD));
    moveRequester(HELD.title, signedInId(), ACCOUNTS.accounts.find((one) => one.id !== signedInId())!.id);

    const joined = ask(bodyOf(HELD));

    expect(joined.status).toBe(200);
    expect(joined.payload.replacing).toBe(true);
    expect(mockState().follows.filter((follow) => follow.title === HELD.title)).toHaveLength(1);
    expect(ask(bodyOf(HELD)).payload.code).toBe("replacement.already_asked");
  });

  it("refuses a show 400 `replacement.film_only` and writes nothing", () => {
    const before = mockState().follows.length;

    const answer = ask(bodyOf(SHOW));

    expect(answer.status).toBe(400);
    expect(answer.payload.code).toBe("replacement.film_only");
    expect(mockState().follows).toHaveLength(before);
  });

  it("refuses a film the library does not hold 409 `replacement.not_held` and writes nothing", () => {
    const before = mockState().follows.length;

    const answer = ask(bodyOf(NOT_HELD));

    expect(answer.status).toBe(409);
    expect(answer.payload.code).toBe("replacement.not_held");
    expect(mockState().follows).toHaveLength(before);
  });
});
