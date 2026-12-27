// Two media of one title: the title names neither.
//
// WHAT MAKES THIS NON-VACUOUS. The lists held carry both, and each reader of a title is asked: the first one held was
// the answer, so a release screen, a membership and a follow's act went to the wrong medium. One medium held by two
// lists, under two providers' numbers, still answers.
import { beforeEach, describe, expect, it, vi } from "vitest";

const world = vi.hoisted(() => ({ lists: [] as unknown[], served: [] as unknown[] }));

vi.mock("./query-client", () => ({
  sharedQueryClient: { getQueryCache: () => ({ getAll: () => world.lists.map((data) => ({ state: { data } })) }) },
  read: async (address: string) => (address.includes("/library/items") ? { items: world.served, total: world.served.length } : world.served),
}));

const { differentMedia, heldIdentity } = await import("./held-identity");
const { followKeyOfTitle } = await import("./follow-key");

const TITLE = "Invented Twin";
const FILM = { title: TITLE, kind: "movie", ids: { tmdb: 1001 }, poster: null };
const SAME = { title: TITLE, kind: "movie", ids: { tvdb: 7, tmdb: "1001" }, poster: "one.jpg" };
const TWIN = { title: TITLE, kind: "movie", ids: { tmdb: 2002 }, poster: null };

beforeEach(() => {
  world.lists = [];
  world.served = [];
});

describe("what the lists held answer a title with", () => {
  it("is the medium, where every record of that title is one medium's", () => {
    world.lists = [[FILM], { items: [SAME] }];
    expect(heldIdentity(TITLE)?.ids).toEqual({ tmdb: 1001 });
  });

  it("is nothing, where two media share it", () => {
    world.lists = [[FILM], { items: [TWIN] }];
    expect(heldIdentity(TITLE)).toBeNull();
  });

  it("is nothing, where a film and a show share one number and the title", () => {
    world.lists = [[FILM, { ...FILM, kind: "show" }]];
    expect(heldIdentity(TITLE)).toBeNull();
  });
});

describe("the key an act crosses a title to", () => {
  it("is none where two follows share the title: the act does not leave", async () => {
    world.served = [FILM, TWIN];
    await expect(followKeyOfTitle(TITLE)).resolves.toBeNull();
  });

  it("is the follow's where one holds it", async () => {
    world.served = [FILM];
    await expect(followKeyOfTitle(TITLE)).resolves.toBe("tmdb:1001");
  });
});

describe("two records", () => {
  it("that share no provider say nothing of being two media", () => {
    expect(differentMedia({ ids: { tmdb: 1 }, kind: "show" }, { ids: { tvdb: 2 }, kind: "show" })).toBe(false);
    expect(differentMedia({ ids: { tmdb: 1 } }, { ids: { tmdb: "1" } })).toBe(false);
    expect(differentMedia({ ids: { tmdb: 1 } }, { ids: { tmdb: 2 } })).toBe(true);
  });
});
