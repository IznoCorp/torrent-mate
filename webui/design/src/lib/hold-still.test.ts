// What keeps a list where it is read (`hold-still.ts`): which controls tell a place, and how far to scroll back.
import { describe, expect, it } from "vitest";

import { carried, isLeftAlone, movedBy, nameOf, owed } from "./hold-still";

/** A control of the page, as far as its name is read. */
const control = (dataset: Record<string, string>, href: string | null = null, textContent = ""): HTMLElement =>
  ({ dataset, textContent, getAttribute: () => href }) as unknown as HTMLElement;

describe("the move of what is read", () => {
  const read = new Map([["a", 200], ["b", 334], ["c", 468]]);

  it("is the one every row made, when one left or came above", () => {
    expect(movedBy(read, new Map([["a", 66], ["b", 200], ["c", 334]]))).toBe(-134);
    expect(movedBy(read, new Map([["new", 200], ["a", 334], ["b", 468], ["c", 602]]))).toBe(134);
  });

  it("is none when the first one stays: what changed is under it", () => {
    expect(movedBy(read, new Map([["a", 200], ["b", 500], ["c", 634]]))).toBe(0);
  });

  it("is none in a gallery whose posters close the gap: most of a line stays on its line", () => {
    expect(movedBy(read, new Map([["a", -28], ["b", 334], ["c", 468]]))).toBe(0);
  });

  it("follows the lines of a gallery, never the poster that changed line", () => {
    expect(movedBy(read, new Map([["a", -57], ["b", 319], ["c", 453]]))).toBe(-15);
  });

  it("is the one of the rows read first when a row between them left in the same answer", () => {
    const four = new Map([...read, ["d", 602], ["e", 736]]);
    expect(movedBy(four, new Map([["a", 278], ["b", 412], ["d", 630], ["e", 764]]))).toBe(78);
    expect(movedBy(four, new Map([["a", 278], ["b", 412], ["c", 496], ["d", 630], ["e", 764]]))).toBe(78);
  });

  it("is none for a list put in another order, or of which nothing is left", () => {
    expect(movedBy(read, new Map([["a", 900], ["b", 66], ["c", 1200]]))).toBe(0);
    expect(movedBy(read, new Map([["z", 200]]))).toBe(0);
  });

  it("is none for a rounding", () => {
    expect(movedBy(read, new Map([["a", 200.4], ["b", 334.4], ["c", 468.4]]))).toBe(0);
  });
});

describe("the name of a control", () => {
  it("is what it opens, whatever its state", () => {
    expect(nameOf(control({ panel: "media:movie:tmdb:1" }))).toBe(nameOf(control({ panel: "media:movie:tmdb:1", pressing: "true" })));
    expect(nameOf(control({ panel: "media:movie:tmdb:1" }))).not.toBe(nameOf(control({ panel: "media:show:tmdb:1" })));
    expect(nameOf(control({}, "/media/tmdb/1?kind=movie"))).toContain("/media/tmdb/1?kind=movie");
  });

  it("is its own for what bears no identifier: two headings are never taken one for the other", () => {
    const [one, other] = [control({ part: "heading" }), control({ part: "heading" })];
    expect(nameOf(one)).toBe(nameOf(one));
    expect(nameOf(one)).not.toBe(nameOf(other));
  });

  it("is another once the element is given to another row: a list drawn by place uses its elements again", () => {
    const row = control({ part: "flux/row" }, null, "12 August, 10:00");
    const before = nameOf(row);
    row.textContent = "11 August, 10:00";
    expect(nameOf(row)).not.toBe(before);
  });
});

describe("who scrolled the view", () => {
  it("is nobody when it did not move, nor when its end came up to it", () => {
    expect(isLeftAlone({ scrollTop: 900, scrollHeight: 3000, clientHeight: 800 }, 900)).toBe(true);
    expect(isLeftAlone({ scrollTop: 700, scrollHeight: 1500, clientHeight: 800 }, 900)).toBe(true);
  });

  it("is somebody when it stands elsewhere: a new drawing taken to its top", () => {
    expect(isLeftAlone({ scrollTop: 0, scrollHeight: 3000, clientHeight: 800 }, 900)).toBe(false);
    expect(isLeftAlone({ scrollTop: 0, scrollHeight: 800, clientHeight: 800 }, 900)).toBe(false);
  });
});

describe("what was read, once scrolled further", () => {
  const tops = new Map([["above", -66], ["a", 200], ["b", 334], ["c", 468], ["under", 702]]);
  const read = { readAt: 900, edge: 60, foot: 600, tops };

  it("moved by as much, and is no longer read when it left by the top", () => {
    expect([...carried({ ...read, scrolled: 1100 })]).toEqual([["b", 134], ["c", 268], ["under", 502]]);
  });

  it("counts what a scroll up uncovered, and no more what went under the foot", () => {
    expect([...carried({ ...read, scrolled: 750 })]).toEqual([["above", 84], ["a", 350], ["b", 484]]);
  });

  it("is what is on the screen when nothing was scrolled", () => {
    expect([...carried({ ...read, scrolled: 900 })].map(([name]) => name)).toEqual(["a", "b", "c"]);
  });
});

describe("what a view owes to the reader", () => {
  const read = { readAt: 900, scrolled: 900, edge: 100, foot: 800, tops: new Map([["a", 200], ["b", 334], ["c", 468]]) };
  const at = (by: number): Map<string, number> => new Map([["a", 200 + by], ["b", 334 + by], ["c", 468 + by]]);

  it("is what the rows moved, when the view was not scrolled", () => {
    expect(owed(read, at(-134), 900)).toBe(-134);
  });

  it("is the departure alone, when a finger scrolled and nothing said so yet", () => {
    expect(owed(read, at(-40 - 134), 940)).toBe(-134);
    expect(owed(read, at(40 - 134), 860)).toBe(-134);
  });

  it("is nothing when the scroll explains it all, or when somebody held the rows already", () => {
    expect(owed(read, at(-40), 940)).toBe(0);
    expect(owed(read, at(0), 766)).toBe(0);
  });
});
