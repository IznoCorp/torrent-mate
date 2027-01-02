// The RWK tab: its torrents on it and nowhere else, its room said against one ceiling, and what is not known said so.
//
// WHAT MAKES THIS NON-VACUOUS. The rows are the tab's own, read in words: an unknown room written « 0 », a ratio
// torrent left among the « Torrents », or a setting's row leading nowhere fails here.
import { beforeAll, describe, expect, it } from "vitest";
import i18next from "../../i18n";
import "../../lib/unit-words";
import { sizeOf } from "../../lib/byte-size";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import type { Download, Setting } from "./queries";
import { roomRows, type RatioKeeper } from "./ratio-tab";
import { holdingOf } from "./ratio-trackers";
import type { TorrentYield } from "./ratio-measures";
import { ORIGIN_MARK, torrentItemMarkup } from "./torrent-card";
import { ratioTorrents, torrentsInView } from "./torrents-in-view";

const GIB = 1024 ** 3;
const [first, second, ...others] = DOWNLOADS as unknown as Download[];
const kept: Download[] = [
  { ...first, provenance: "ratio", crossSeed: null, tracker: "c411", sizeBytes: 3 * GIB, deadlineState: "met" },
  { ...second, provenance: "ratio", crossSeed: null, tracker: "c411", sizeBytes: 2 * GIB, deadlineState: "dated" },
];
const ROOM: RatioKeeper = {
  clientAvailable: true, clientOff: false, tag: "rwk-prod", ceilingBytes: 100 * GIB, usedBytes: 40 * GIB, othersBytes: 0,
  freeSpaceFloorBytes: 150 * GIB, freeSpaceBytes: 800 * GIB, folderSet: true,
  mode: "off", trackers: [], engineRunning: true,
};
const SETTINGS = [{ file: "watch_seed", key: "rwk.disk_ceiling_gb", type: "number", raw: 100 }] as unknown as Setting[];

const say = (key: string, values: Record<string, unknown> = {}): string => i18next.t(`screens.rwk.${key}`, values);
const rowOf = (room: Partial<RatioKeeper>, fact: string, { settings = SETTINGS, writable = true } = {}) =>
  roomRows({ ...ROOM, ...room }, settings, writable, say).find((row) => row.fact === fact);

beforeAll(async () => { await i18next.changeLanguage("en"); });

describe("the torrents kept for the ratio", () => {
  it("are on RWK's tab and never among the Torrents, whatever the filters", () => {
    const entries = [...kept, ...others];
    expect(ratioTorrents(entries)).toEqual(kept);
    expect(torrentsInView(entries, { tracker: "", obligation: "" })).toEqual(others.filter((one) => one.provenance !== "ratio"));
    expect(torrentsInView(entries, { tracker: "c411", obligation: "done" })).not.toContain(kept[0]);
  });

  it("wear a mark of their own", () => {
    const markup = torrentItemMarkup(kept[0], undefined, false, () => undefined);
    expect(markup).toContain(`data-origin="${ORIGIN_MARK.ratio.value}"`);
    expect(markup).toContain("Kept by RWK");
  });
});

describe("the room RWK takes", () => {
  it("is said against the ceiling, with what the other environments take", () => {
    expect(rowOf({ othersBytes: 5 * GIB }, "used")).toMatchObject({
      value: `${sizeOf(40 * GIB)} of ${sizeOf(100 * GIB)}`, secondaryLine: `including ${sizeOf(5 * GIB)} for the application's other installations`,
    });
    expect(rowOf({}, "used")?.secondaryLine).toBeUndefined();
  });

  it("is unknown when it cannot be read, never 0", () => {
    expect(rowOf({ usedBytes: null, othersBytes: null }, "used")?.value).toBe("unknown");
  });

  it("says the ceiling is reached", () => {
    expect(rowOf({ usedBytes: 100 * GIB }, "used")).toMatchObject({ tone: "warning", secondaryLine: say("full") });
  });

  it("says a disk too full, one not read, and no folder chosen apart", () => {
    const line = (room: Partial<RatioKeeper>) => rowOf(room, "floor")?.secondaryLine;
    expect(line({})).toBe(say("free", { size: sizeOf(800 * GIB) }));
    expect(line({ freeSpaceBytes: 90 * GIB })).toBe(say("freeShort", { size: sizeOf(90 * GIB) }));
    expect(line({ freeSpaceBytes: null })).toBe(say("freeUnread"));
    expect(line({ freeSpaceBytes: null, folderSet: false })).toBe(say("freeNoFolder"));
  });

  it("leads to the setting it reads, and nowhere for a setting not served", () => {
    expect(rowOf({}, "ceiling")?.target).toEqual({ bound: "watch_seed:rwk.disk_ceiling_gb" });
    expect(rowOf({}, "folder")?.target).toBeUndefined();
  });
});

describe("an account that may not change a setting", () => {
  // THE FILE NO SAVE WRITES, whose row says it cannot be changed here to whoever may write.
  const BY_HAND = [{ file: "local", key: "rwk.disk_ceiling_gb", type: "number", raw: 100 }] as unknown as Setting[];

  it("reads the figure and is invited to nothing", () => {
    expect(rowOf({}, "ceiling", { settings: BY_HAND })?.secondaryLine).toContain("cannot be changed from this page");
    expect(rowOf({}, "ceiling", { settings: BY_HAND })?.secondaryLine).not.toMatch(/json5|local/);
    for (const settings of [SETTINGS, BY_HAND]) {
      const row = rowOf({}, "ceiling", { settings, writable: false });
      expect(row).toMatchObject({ value: sizeOf(100 * GIB), secondaryLine: say("ceilingScope") });
      expect(row?.target).toBeUndefined();
    }
  });
});

describe("what each tracker holds", () => {
  it("adds up its torrents, what they sent and what still owes", () => {
    const yields = [
      { infoHash: kept[0].infoHash, uploadedBytes: 7 * GIB, recent: { uploadedBytes: 5 * GIB } },
      // TAKEN AN HOUR AGO, it has no day of readings: what its own card says it sent counts all the same.
      { infoHash: kept[1].infoHash, uploadedBytes: GIB, recent: null },
    ] as unknown as TorrentYield[];
    expect(holdingOf(kept, yields)).toEqual({
      held: `2 torrents · ${sizeOf(5 * GIB)}`,
      sent: say("sent", { count: 2, size: sizeOf(8 * GIB) }),
      owed: say("owed", { count: 1 }),
    });
  });

  it("says sending is not measured, never 0", () => {
    expect(holdingOf(kept, undefined).sent).toBe(say("sentUnknown"));
  });
});
