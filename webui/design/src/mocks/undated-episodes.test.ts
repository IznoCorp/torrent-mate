// The mock counts the undated episodes of a show that is over, as the server does (`undated_aired_by`).
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import MEDIA_SHEETS from "./seeds/media-sheets.json";
import { routes } from "./handlers";
import { resolve } from "./router";
import { resetMockState } from "./state";

type Listed = { number: number; airDate: string | null }[];
const SHOW = (MEDIA_SHEETS as unknown as Record<string, { status: string; ids: { tvdb: number }; episodes: Record<string, Listed> }>)["The Wrong Mans"];
const BEFORE = structuredClone({ status: SHOW.status, episodes: SHOW.episodes });

/** What the seasons read answers of the show. */
function seasons(): { aired: Record<string, number | null>; missing: Record<string, number[]> } {
  const path = `/media/tvdb/${SHOW.ids.tvdb}/seasons`;
  const found = resolve(routes(), "GET", path)!;
  return found.route.handle({ path, parameters: found.parameters, query: new URLSearchParams(), body: undefined }) as never;
}

describe("a show whose catalogue dates one episode of eight", () => {
  beforeEach(() => {
    resetMockState();
    for (const listed of Object.values(SHOW.episodes)) for (const one of listed) one.airDate = null;
    SHOW.episodes["1"][0].airDate = "2013-09-24";
  });
  afterEach(() => void Object.assign(SHOW, structuredClone(BEFORE)));

  it("counts them all once over", () => {
    expect(seasons().aired).toEqual({ "1": 6, "2": 2 });
  });

  it("counts by the dates while it runs, or while one is dated ahead", () => {
    SHOW.status = "continuing";
    expect(seasons().aired).toEqual({ "1": 1, "2": 0 });
    SHOW.status = "ended";
    SHOW.episodes["2"][1].airDate = "2099-01-01";
    expect(seasons().aired).toEqual({ "1": 1, "2": 0 });
  });

  it("says every held number its catalogue skips, below its last too", () => {
    SHOW.episodes["1"].splice(1, 1);
    const [first] = (seasons() as unknown as { seasons: { offCatalogue: number[] }[] }).seasons;
    expect(first.offCatalogue).toEqual([2]);
  });
});
