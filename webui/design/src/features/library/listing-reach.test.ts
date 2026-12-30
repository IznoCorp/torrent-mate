// The library's index speaks of the very rows its pages carry, and only the pages on screen are read.
import { describe, expect, it } from "vitest";
import { titleLetter } from "../../lib/title-order";
import { routes } from "../../mocks/handlers";
import { resolve } from "../../mocks/router";
import { farPages, ROWS_PER_PAGE } from "./listing-reach";

type Answer = {
  by: string | null;
  matching: number;
  marks: { value: string; position: number }[];
  items: { title: string }[];
};

/**
 * What the mock layer answers a read of the library.
 *
 * @param path The read, its query included.
 * @returns The answer.
 */
function answered(path: string): Answer {
  const [address, query] = path.split("?");
  const found = resolve(routes(), "GET", `/library/${address}`);
  if (found === null) throw new Error(`no route answers ${address}`);
  return found.route.handle({ path: address, parameters: found.parameters, query: new URLSearchParams(query), body: undefined }) as Answer;
}

describe("the index of the listing", () => {
  it.each(["sort=az", "sort=az&reversed=1", "sort=az&category=movies"])("marks the rows the pages carry, asked %s", (query) => {
    const index = answered(`index?${query}`);
    const titles: string[] = [];
    for (let page = 0; titles.length < index.matching; page += 1)
      titles.push(...answered(`items?${query}&page=${page}`).items.map((row) => row.title));
    expect(titles).toHaveLength(index.matching);
    for (const { value, position } of index.marks) {
      expect(titleLetter(titles[position])).toBe(value);
      if (position > 0) expect(titleLetter(titles[position - 1])).not.toBe(value);
    }
  });

  it("marks nothing for « ce qu'il manque »", () => { // french-ok: the sort's own name
    expect(answered("index?sort=missing").by).toBeNull();
  });

  it("marks nothing for a search, whose best answers come first", () => {
    expect(answered("items?sort=az&query=le").items.length).toBeGreaterThan(0);
    expect(answered("index?sort=az&query=le").by).toBeNull();
  });
});

describe("the pages read around the rows on screen", () => {
  it("are those of the screen, never the ones before it", () => {
    expect(farPages([470, 500], 24, 1000)).toEqual([19, 20]);
  });

  it("leave out the rows held from the top, and stop at the end", () => {
    expect(farPages([0, 30], ROWS_PER_PAGE * 2, 1000)).toEqual([]);
    expect(farPages([999, 1000], 24, 1000)).toEqual([41]);
  });

  it("are every one a wide screen draws", () => {
    expect(farPages([470, 580], 24, 1000)).toEqual([19, 20, 21, 22, 23, 24]);
  });
});
