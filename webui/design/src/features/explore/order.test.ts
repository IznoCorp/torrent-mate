// The one order of films and shows together, and what a list still being read may already show.
import { describe, expect, it } from "vitest";

import { inOrder, together } from "./order";
import { aTitle } from "./title-sample";
import type { ExploreTitle } from "./types";

const film = (tmdbId: number, releaseDate: string, title = `F${tmdbId}`) => aTitle({ tmdbId, releaseDate, title });
const show = (tmdbId: number, releaseDate: string, title = `S${tmdbId}`) => aTitle({ kind: "show", tmdbId, releaseDate, title });
const names = (titles: readonly ExploreTitle[]) => titles.map((title) => title.title);

describe("films and shows together", () => {
  it("are one list, newest first", () => {
    expect(names(together([
      { titles: [film(1, "2024-01-01"), film(2, "2019-01-01")], more: false },
      { titles: [show(1, "2022-01-01"), show(2, "2010-01-01")], more: false },
    ]))).toEqual(["F1", "S1", "F2", "S2"]);
  });

  it("hold back what a page still to read could come before", () => {
    // More films older than 2019 are to come: a show of 2010 drawn now would move down under them.
    expect(names(together([
      { titles: [film(1, "2024-01-01"), film(2, "2019-01-01")], more: true },
      { titles: [show(1, "2022-01-01"), show(2, "2010-01-01")], more: false },
    ]))).toEqual(["F1", "S1", "F2"]);
  });

  it("show nothing while one of the two has not answered at all", () => {
    expect(together([{ titles: [], more: true }, { titles: [show(1, "2022-01-01")], more: false }])).toEqual([]);
  });
});

describe("the orders of a list", () => {
  const titles = [film(1, "2024-01-01", "Le Verger"), show(1, "2022-01-01", "Aube"), film(2, "2019-01-01", "Zone")];

  it("newest, oldest and by title, the article left out", () => {
    expect(names(inOrder(titles, undefined))).toEqual(["Le Verger", "Aube", "Zone"]);
    expect(names(inOrder(titles, "oldest"))).toEqual(["Zone", "Aube", "Le Verger"]);
    expect(names(inOrder(titles, "title"))).toEqual(["Aube", "Le Verger", "Zone"]);
  });
});
