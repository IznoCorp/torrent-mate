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

  it("is the one of the lines when a poster of two controls goes to the line above, beside the others", () => {
    const line = new Map([["a poster", 200], ["a mark", 200], ["b", 200], ["c", 200], ["d", 200], ["e", 200]]);
    const sides = new Map([...line.keys()].map((name, at) =>
      [name, name.startsWith("a") ? [0, 100, 50] as const : [at * 110, at * 110 + 100, 50] as const]));
    const closed = new Map([["a poster", -57], ["a mark", -57], ["b", 185], ["c", 185], ["d", 185], ["e", 185]]);
    expect(movedBy(line, closed, sides)).toBe(-15);
  });

  it("is the one of the others when the first card is sent to the end of its list, however many controls it bears", () => {
    const cards = new Map([["a poster", 200], ["a body", 204], ["b", 334], ["c", 468], ["d", 602]]);
    const sent = new Map([["a poster", 4100], ["a body", 4104], ["b", 200], ["c", 334], ["d", 468]]);
    expect(movedBy(cards, sent)).toBe(-134);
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
  const tops = new Map([["a", 200], ["b", 334], ["c", 468]]);
  const read = { readAt: 900, scrolled: 900, edge: 100, foot: 800, tops, sides: new Map() };
  const at = (by: number): Map<string, number> => new Map([["a", 200 + by], ["b", 334 + by], ["c", 468 + by]]);

  it("is what the rows moved, when the view was not scrolled", () => {
    expect(owed(read, at(-134), 900)).toBe(-134);
  });

  it("is the departure alone, when a finger scrolled and nothing said so yet", () => {
    expect(owed(read, at(-40 - 134), 940)).toBe(-134);
    expect(owed(read, at(40 - 134), 860)).toBe(-134);
  });

  it("is what the column read moved, when a finger scrolled as it grew beside another", () => {
    const sides = new Map([["a", [0, 640, 50] as const], ["b", [700, 1000, 300] as const], ["c", [0, 640, 50] as const]]);
    const grown = new Map([["a", 230 + 500], ["b", 334 + 30], ["c", 498 + 500]]);
    expect(owed({ ...read, sides }, grown, 870)).toBe(500);
  });

  it("is nothing when the scroll explains it all, or when somebody held the rows already", () => {
    expect(owed(read, at(-40), 940)).toBe(0);
    expect(owed(read, at(0), 766)).toBe(0);
  });
});

describe("two columns, of which one alone grows", () => {
  const before = new Map([["narrow 0", 190], ["wide 0", 200], ["wide 1", 260], ["narrow 1", 300], ["narrow 2", 310], ["wide 2", 320], ["whole", 500]]);
  const sides = new Map([...before.keys()].map((name) =>
    [name, name === "whole" ? [0, 1000, 50] as const : name.startsWith("wide") ? [0, 640, 50] as const : [680, 1000, 50] as const]));
  const after = (moving: RegExp): Map<string, number> =>
    new Map([...before].map(([name, top]) => [name, moving.test(name) ? top + 74 : top]));

  it("follows the wider one, whatever stands first", () => {
    expect(movedBy(before, after(/wide|whole/), sides)).toBe(74);
  });

  it("follows the wider one even when it bears fewer controls", () => {
    const two = new Map([["narrow 0", 148], ["narrow 1", 223], ["narrow 2", 300], ["wide 0", 239]]);
    const grown = new Map([...two].map(([name, top]) => [name, name.startsWith("wide") ? top + 74 : top]));
    expect(movedBy(two, grown, sides)).toBe(74);
  });

  it("stays where it is when the narrower one grows", () => {
    expect(movedBy(before, after(/narrow/), sides)).toBe(0);
  });

  it("is not one column whose row left in the middle: those above keep their place, however few", () => {
    const one = new Map([...before.keys()].map((name) => [name, [0, 1000, 50] as const]));
    expect(movedBy(before, after(/wide|whole|narrow 1/), one)).toBe(0);
  });

  it("follows the wider one when what is on screen of it starts under the end of the other", () => {
    const seen = new Map([["narrow 0", 120], ["wide 0", 300]]);
    expect(movedBy(seen, new Map([["narrow 0", 120], ["wide 0", 800]]), sides)).toBe(500);
  });

  it("is not one column whose rows, under a narrow control that stayed, bear a button at their right", () => {
    const rows = new Map([["narrow", 100], ["link 1", 200], ["button 1", 210], ["link 2", 300], ["button 2", 310]]);
    const across = new Map([...rows.keys()].map((name) =>
      [name, name.startsWith("link") ? [0, 400, 80] as const : name === "narrow" ? [0, 200, 40] as const : [700, 1000, 40] as const]));
    const pushed = new Map([...rows].map(([name, top]) => [name, name === "narrow" ? top : top + 60]));
    expect(movedBy(rows, pushed, across)).toBe(0);
  });
});
