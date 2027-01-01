// Which row's detail stands beside its list, and what the address says of it.
import { beforeEach, describe, expect, it } from "vitest";
import { createDockedChoice, type DockedList } from "./docked-choice";

/** A list of rows, the address of its entry, and what was shown and written. */
const world = {
  rows: [] as string[], folded: [] as string[], loading: false, addressed: undefined as string | undefined,
  unread: new Set<string>(), asked: [] as string[],
  shown: [] as (string | null)[], written: [] as (string | undefined)[], refused: [] as string[],
};
const list: DockedList = {
  rows: () => ({ all: [...world.rows, ...world.folded], drawn: world.rows }),
  loading: () => world.loading,
  addressOf: (key) => (world.unread.has(key) ? undefined : key.replace("media:show:", "follow:")),
  read: (key) => void world.asked.push(key),
  addressed: () => world.addressed,
  show: (key) => void world.shown.push(key),
  write: (address) => {
    world.addressed = address;
    world.written.push(address);
  },
  unclaimed: (address) => void world.refused.push(address),
};
const lastShown = () => world.shown.at(-1);
let choice = createDockedChoice(list);

beforeEach(() => {
  Object.assign(world, { rows: ["a", "b", "c"], folded: [], loading: false, addressed: undefined, shown: [], written: [], refused: [], unread: new Set(), asked: [] });
  choice = createDockedChoice(list);
});

describe("the detail beside its list", () => {
  it("opens the first row by default, and writes no address", () => {
    choice.arrive();
    expect(lastShown()).toBe("a");
    expect(world.written).toEqual([]);
  });

  it("writes the address of a row chosen, once", () => {
    choice.arrive();
    choice.choose("b");
    choice.settle();
    expect(lastShown()).toBe("b");
    expect(world.written).toEqual(["b"]);
  });

  it("keeps the row shown when another arrives above it", () => {
    choice.arrive();
    world.rows = ["new", "a", "b"];
    choice.settle();
    expect(lastShown()).toBe("a");
  });

  it("chooses the next row when the one shown leaves, and names it only where a row was named", () => {
    choice.arrive();
    world.rows = ["b", "c"];
    choice.settle();
    expect([lastShown(), world.written]).toEqual(["b", []]);
    choice.choose("c");
    world.rows = ["b"];
    choice.settle();
    expect([lastShown(), world.written]).toEqual(["b", ["c", "b"]]);
  });

  it("shows nothing and names nothing once the list is empty, then the first row that comes", () => {
    choice.arrive();
    choice.choose("b");
    world.rows = [];
    choice.settle();
    expect([lastShown(), world.addressed]).toEqual([null, undefined]);
    world.rows = ["z"];
    choice.settle();
    expect([lastShown(), world.addressed]).toEqual(["z", undefined]);
  });

  it("waits while the list is being read", () => {
    world.rows = [];
    world.loading = true;
    choice.arrive();
    expect(world.shown).toEqual([]);
  });

  it("opens the row the address names, by its key or by its detail's own address, folded or not", () => {
    world.rows = ["a", "media:show:tvdb:1"];
    world.folded = ["media:show:tvdb:2"];
    world.addressed = "follow:tvdb:1";
    choice.arrive();
    expect(lastShown()).toBe("media:show:tvdb:1");
    choice.claim("follow:tvdb:2");
    expect(lastShown()).toBe("media:show:tvdb:2");
    expect(world.refused).toEqual([]);
  });

  it("keeps the address waiting until the list is read, then gives back one no row has", () => {
    Object.assign(world, { rows: [], loading: true, addressed: "follow:tvdb:9" });
    choice.arrive();
    expect(world.refused).toEqual([]);
    Object.assign(world, { rows: ["a"], loading: false });
    choice.settle();
    expect([world.refused, lastShown()]).toEqual([["follow:tvdb:9"], "a"]);
  });

  it("reads a row that may be the one before it gives the address back", () => {
    Object.assign(world, { rows: ["a", "media:show:tvdb:1"], unread: new Set(["media:show:tvdb:1"]), addressed: "follow:tvdb:1" });
    choice.arrive();
    expect([world.asked, world.refused, world.shown]).toEqual([["media:show:tvdb:1"], [], []]);
    world.unread.clear();
    choice.settle();
    expect([world.refused, lastShown()]).toEqual([[], "media:show:tvdb:1"]);
  });

  it("names no row by an address its detail may not travel at", () => {
    world.unread = new Set(["b"]);
    choice.arrive();
    choice.choose("b");
    expect(world.written).toEqual([]);
    world.unread.clear();
    choice.settle();
    expect(world.written).toEqual(["b"]);
  });

  it("names the row again when the page rewrote its address without it", () => {
    choice.arrive();
    choice.choose("b");
    world.addressed = undefined;
    choice.settle();
    expect(world.addressed).toBe("b");
  });

  it("obeys the entry a Back lands on, and writes nothing on it", () => {
    choice.arrive();
    choice.choose("b");
    world.addressed = undefined;
    choice.landed();
    choice.settle();
    expect([lastShown(), world.written]).toEqual(["b", ["b"]]);
    world.addressed = "c";
    choice.landed();
    choice.settle();
    expect([lastShown(), world.written]).toEqual(["c", ["b"]]);
  });

  it("starts again on another list", () => {
    choice.arrive();
    choice.choose("b");
    world.addressed = undefined;
    world.rows = ["x", "b"];
    choice.arrive();
    expect([lastShown(), world.addressed]).toEqual(["x", undefined]);
  });

  it("gives back an address still waiting for the list when the list turns out to hold nothing", () => {
    Object.assign(world, { rows: [], loading: true, addressed: "ladder:41" });
    choice.arrive();
    expect(choice.leave()).toEqual({ chosen: null, waiting: "ladder:41" });
  });

  it("says what was chosen by the reader when the two stand side by side no more", () => {
    choice.arrive();
    expect(choice.leave()).toEqual({ chosen: null, waiting: undefined });
    choice.arrive();
    choice.choose("b");
    expect(choice.leave()).toEqual({ chosen: "b", waiting: undefined });
    choice.settle();
    expect(lastShown()).toBe("b");
  });
});
