// What the panels say of the ratio module's measures (form B): a figure says what it rests on.
//
// WHAT THIS HOLDS. An unknown cost, a period the records do not cover, a history too short and a torrent no sweep
// has read are each said as what they are, never as a zero nor as free; and this environment's counted downloads
// are never presented as the account's volumes. Every figure below is invented.
import { describe, expect, it } from "vitest";
import "../../i18n";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import OBLIGATIONS from "../../mocks/seeds/obligations.json";
import { producerFor, type FactLine, type PanelDescriptor } from "../../ui/panel/contract";
import { countedBlocks, yieldBlocks, type RatioCosts, type TorrentYield } from "./ratio-measures";
import { factsOf } from "./panel-torrent";
import type { Download } from "./queries";
import { torrentItemMarkup } from "./torrent-card";

const GIB = 1024 ** 3;
// 1 October 2026, noon in Paris.
const SINCE = 1_790_848_800;

/** The fact lines of the blocks, as « label: value ». */
function linesOf(blocks: NonNullable<PanelDescriptor["blocs"]>): string[] {
  return blocks.flatMap((one) => (one?.type === "faits" ? (one.lignes as FactLine[]) : [])).map((line) => `${line.c}: ${line.v}`);
}

/** The totals of one tracker over periods: how many days, where they start, what was taken. */
function costs(...periods: [number | null, number, Partial<RatioCosts["periods"][0]["trackers"][0]>?][]): RatioCosts {
  return {
    since: SINCE,
    periods: periods.map(([days, startsAt, taken]) => ({
      days, startsAt,
      trackers: taken === undefined ? []
        : [{ tracker: "c411", grabs: 1, takenBytes: GIB, countedBytes: GIB, unknownGrabs: 0, ...taken }],
    })),
  };
}

describe("the counted downloads of this environment on a tracker", () => {
  it("say an unknown cost apart from the total, and a period with no grab as such", () => {
    const blocks = countedBlocks("c411", costs(
      [7, SINCE + 100], [30, SINCE + 50, { grabs: 2, countedBytes: 3 * GIB }],
      [null, SINCE, { grabs: 4, countedBytes: 3 * GIB, unknownGrabs: 2 }],
    ));
    expect(linesOf(blocks)).toEqual([
      "7 derniers jours: aucune prise", // french-ok: the rendered words
      "30 derniers jours: 3,0 Gio (2 prises)", // french-ok: the rendered words
      "Depuis le 1 octobre: 3,0 Gio (2 prises) · 2 prises au coût inconnu", // french-ok: the rendered words
    ]);
    expect(blocks[0]).toMatchObject({ type: "note" });
    expect(JSON.stringify(blocks[0])).toContain("pas le volume du compte."); // french-ok: the rendered words
  });

  it("give no figure when every cost is unknown", () => {
    expect(linesOf(countedBlocks("c411", costs([null, SINCE, { countedBytes: 0, unknownGrabs: 1 }]))))
      .toEqual(["Depuis le 1 octobre: 1 prise au coût inconnu"]); // french-ok: the rendered words
  });

  it("never name a period the records do not cover whole", () => {
    const lines = linesOf(countedBlocks("c411", costs([7, SINCE, {}], [30, SINCE, {}], [null, SINCE, {}])));
    expect(lines).toEqual(["Depuis le 1 octobre: 1,0 Gio (1 prise)"]); // french-ok: the rendered words
  });

  it("say nothing while their read has not answered, and unknown where nothing is recorded", () => {
    expect(countedBlocks("c411", undefined)).toEqual([]);
    expect(JSON.stringify(countedBlocks("c411", { since: null, periods: [] }))).toContain("inconnus"); // french-ok: the rendered words
  });
});

const GIVEN: TorrentYield = {
  infoHash: "a", tracker: "c411", sizeBytes: 4 * GIB, uploadedBytes: 6 * GIB, ratio: 1.5,
  addedAt: SINCE - 20 * 86400, sampledAt: SINCE, recent: { days: 6.9, uploadedBytes: GIB, ratio: 0.25 },
};

describe("a torrent's yield", () => {
  it("is said since its add and over the days it really rests on, with its reading's date", () => {
    const blocks = yieldBlocks(GIVEN, false);
    const [sinceAdded, recent] = linesOf(blocks);
    expect(sinceAdded).toMatch(/: 1,50 Gio par Gio gardé$/); // french-ok: the rendered words
    expect([recent]).toEqual([
      "Rendement sur 7 jours: 0,25 Gio par Gio gardé", // french-ok: the rendered words
    ]);
    expect(JSON.stringify(blocks)).toContain("1 octobre"); // french-ok: the rendered words
  });

  it("says too few readings, and a torrent no sweep has read, never a zero", () => {
    expect(linesOf(yieldBlocks({ ...GIVEN, recent: null }, false))[1]).toBe("Rendement récent: pas assez de relevés"); // french-ok: the rendered words
    expect(linesOf(yieldBlocks(undefined, false))).toEqual(["Rendement: pas encore relevé"]); // french-ok: the rendered words
  });

  it("says a cross-seed's files are its original's too", () => {
    expect(JSON.stringify(yieldBlocks(GIVEN, true))).toContain("qu'il partage avec l'original"); // french-ok: the rendered words
  });
});

const [first] = DOWNLOADS as unknown as Download[];
const seeded: Download = { ...first, crossSeed: null };
const cost = (downloadFactor: number | null) =>
  ({ sizeBytes: GIB, downloadFactor, costBytes: downloadFactor === null ? null : GIB * downloadFactor });

/** The cost mark of an entry's card, or null when it wears none. */
function markOf(entry: Download): string | null {
  const markup = torrentItemMarkup(entry, undefined, false, () => undefined);
  return /data-part="torrents\/ratio-cost"[^>]*>(?:<[^>]*>)*([^<]+)</.exec(markup)?.[1] ?? null;
}

/** The value of the panel's cost line, or undefined when it prints none. */
function lineOf(entry: Download): string | undefined {
  return factsOf(entry, undefined).find((line) => line.c === "Coût ratio")?.v; // french-ok: the rendered words
}

describe("what taking a torrent cost", () => {
  it("is on its card and its panel, unknown said unknown", () => {
    expect(markOf({ ...seeded, ratioCost: cost(1) })).toBe("Coût ratio : 1,0 Gio"); // french-ok: the rendered words
    expect(markOf({ ...seeded, ratioCost: cost(null) })).toBe("Coût ratio : inconnu"); // french-ok: the rendered words
    expect(lineOf({ ...seeded, ratioCost: cost(1) })).toBe("1,0 Gio");
    expect(lineOf({ ...seeded, ratioCost: cost(null) })).toBe("inconnu"); // french-ok: the rendered words
  });

  it("is nil on the panel of a freeleech one, whose card already says it", () => {
    expect(markOf({ ...seeded, freeleech: true, ratioCost: cost(0) })).toBeNull();
    expect(lineOf({ ...seeded, freeleech: true, ratioCost: cost(0) })).toBe("nul"); // french-ok: the rendered words
  });

  it("stands beside its yield, for a complete torrent alone and for one that left the client", () => {
    const blocksOf = (entry: Download | null) => {
      const owed = { ...OBLIGATIONS[0], infoHash: first.infoHash, sourceTracker: first.tracker };
      const cache = { held: (key: string[]) => (key[0].endsWith("downloads") ? { downloads: entry === null ? [] : [entry] } : { items: [owed] }) };
      return producerFor("torrent")!(`${first.infoHash}:${first.tracker}`, cache as never)!.blocs!.filter((one) => one?.type === "torrentYield");
    };
    expect(blocksOf({ ...seeded, progress: 1 })).toEqual([{ type: "torrentYield", infoHash: first.infoHash, shared: false, left: false }]);
    expect(blocksOf({ ...seeded, progress: 0.4 })).toEqual([]);
    expect(blocksOf(null)).toMatchObject([{ left: true }]);
  });

  it("is said nowhere for an entry no grab of the application took", () => {
    expect(markOf({ ...seeded, ratioCost: null })).toBeNull();
    expect(lineOf({ ...seeded, ratioCost: null })).toBeUndefined();
  });
});
