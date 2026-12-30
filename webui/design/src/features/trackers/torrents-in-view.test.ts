// The two filters of « Torrents » add up, and an obligation nobody can state is never told over.
import { describe, expect, it } from "vitest";
import type { Schemas } from "../../lib/contract-schemas";
import { roomOf, torrentFilters, torrentsInView, weightOf } from "./torrents-in-view";

type Download = Schemas["Download"];

/** An entry reduced to what the filters read. */
const entry = (name: string, tracker: string, deadlineState: Download["deadlineState"], sizeBytes = 1) =>
  ({ name, tracker, deadlineState, sizeBytes }) as Download;

const ENTRIES = [
  entry("met", "c411", "met", 10),
  entry("released", "tr4ker", "released", 20),
  entry("dated", "c411", "dated", 30),
  entry("undated", "c411", "owedUndated"),
  entry("unwritten", "c411", "rulesUnwritten"),
  entry("unknown", "c411", "rulesUnknown"),
  entry("no seed time", "c411", "seedTimeUnknown"),
  entry("breached", "c411", "breached"),
];
const names = (entries: Download[]) => entries.map((one) => one.name);

describe("the torrents in view", () => {
  it("holds over the met and the released alone, and every other state on the other side", () => {
    expect(names(torrentsInView(ENTRIES, { tracker: "", obligation: "done" }))).toEqual(["met", "released"]);
    expect(names(torrentsInView(ENTRIES, { tracker: "", obligation: "open" })))
      .toEqual(["dated", "undated", "unwritten", "unknown", "no seed time", "breached"]);
  });

  it("adds the tracker to the obligation, and keeps every entry with no filter", () => {
    expect(names(torrentsInView(ENTRIES, { tracker: "c411", obligation: "done" }))).toEqual(["met"]);
    expect(torrentsInView(ENTRIES, { tracker: "", obligation: "" })).toHaveLength(ENTRIES.length);
  });

  it("reads a value no pill offers as no filter", () => {
    expect(torrentFilters({ trackersObligation: "other" })).toEqual({ tracker: "", obligation: "" });
    expect(torrentFilters({ trackersFilter: "c411", trackersObligation: "done" })).toEqual({ tracker: "c411", obligation: "done" });
  });

  it("weighs the copies of one torrent once: they share their files", () => {
    expect(weightOf([entry("a", "c411", "met", 10), entry("a", "tr4ker", "met", 10), entry("b", "c411", "met", 10)])).toBe(20);
  });

  it("never counts as room to win the files a copy on another tracker still owes", () => {
    // « Short Cuts : Potiche » on dev, 2026-12-30: over on V3X, owed on C411, one folder on the disk.
    const all = [
      entry("potiche", "v3x", "met", 14), entry("potiche", "c411", "dated", 14), entry("interstellar", "v3x", "met", 15),
    ];
    const over = torrentsInView(all, { tracker: "", obligation: "done" });
    expect(roomOf(over, all)).toEqual({ bytes: 15, owedElsewhere: 1 });
    // THE OTHER COPY COUNTS WHATEVER THE TRACKER IN FORCE: the pill hides it, the disk does not.
    expect(roomOf(torrentsInView(all, { tracker: "v3x", obligation: "done" }), all)).toEqual({ bytes: 15, owedElsewhere: 1 });
  });

  it.each(["owedUndated", "rulesUnwritten", "rulesUnknown", "seedTimeUnknown", "breached"] as const)(
    "holds the files back for a copy whose obligation is %s", (state) => {
      const all = [entry("a", "v3x", "met", 14), entry("a", "c411", state, 14)];
      expect(roomOf([all[0]!], all)).toEqual({ bytes: 0, owedElsewhere: 1 });
    });

  it("gives the room back, once, when every copy is over", () => {
    const all = [entry("a", "v3x", "met", 14), entry("a", "c411", "released", 14)];
    expect(roomOf(all, all)).toEqual({ bytes: 14, owedElsewhere: 0 });
  });
});
