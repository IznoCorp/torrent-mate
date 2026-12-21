// Row 533 (D14): the seasons read names the kind the address names, and a film's
// read and a show's read that share one number are two cache entries.
import { describe, expect, it, vi } from "vitest";

const asked: string[] = [];
vi.mock("./query-client", () => ({
  read: async (path: string) => {
    asked.push(path);
    return { seasons: [], owned: {}, aired: {} };
  },
}));

const { seasonsQuery } = await import("./season-rows");

describe("the seasons query", () => {
  it("asks the one kind the address names", async () => {
    asked.length = 0;
    await seasonsQuery("tmdb", "53565", "show").queryFn();
    await seasonsQuery("tmdb", "53565").queryFn();
    expect(asked).toEqual(["/api/v1/media/tmdb/53565/seasons?kind=show", "/api/v1/media/tmdb/53565/seasons"]);
  });

  it("keys a film and a show of one number apart", () => {
    const keys = [seasonsQuery("tmdb", "53565", "movie"), seasonsQuery("tmdb", "53565", "show"), seasonsQuery("tmdb", "53565")]
      .map((query) => JSON.stringify(query.queryKey));
    expect(new Set(keys).size).toBe(3);
  });
});
