// What this environment's own grabs cost in ratio and what its torrents gave back
// (the ratio module, form B): the blocks a tracker's and a torrent's panel draw.
//
// MEASURED AND SHOWN ONLY: no verb stands here, and no word invites one. A figure
// says what it rests on — since when, over how many days, how many grabs of an
// unknown cost — and an account's volumes are never said to be this environment's.
import i18next from "i18next";
import type { Schemas } from "../../lib/contract-schemas";
import { sizeOf, written } from "../../lib/byte-size";
import { timeOfDay } from "../../lib/clock";
import type { FactLine, PanelDescriptor } from "../../ui/panel/contract";
import { dayOf } from "./format";

/** The counted downloads of this environment's grabs. */
export type RatioCosts = Schemas["RatioCosts"];

/** What one torrent gave back for the room it takes. */
export type TorrentYield = Schemas["TorrentYield"];

type Blocks = NonNullable<PanelDescriptor["blocs"]>;

/** The key of the counted downloads. */
export const ratioCostsKey = ["/api/v1/trackers/ratio-costs"];

/** The key of the torrents' yields. */
export const torrentYieldsKey = ["/api/v1/trackers/yields"];

/**
 * What was counted over one period, and what is not known of it.
 *
 * @param counted The tracker's total; undefined when nothing was taken from it.
 * @returns The total in words, an unknown part said apart and never counted 0.
 */
function countedWords(counted: Schemas["CountedDownload"] | undefined): string {
  if (counted === undefined || counted.grabs === 0) return i18next.t("screens.trackers.counted.none");
  const known = counted.grabs - counted.unknownGrabs;
  const unknown = i18next.t("screens.trackers.counted.unknown", { count: counted.unknownGrabs });
  if (known === 0) return unknown;
  const said = i18next.t("screens.trackers.counted.known", { count: known, size: sizeOf(counted.countedBytes) });
  return counted.unknownGrabs === 0 ? said : `${said} · ${unknown}`;
}

/**
 * The counted downloads of this environment on one tracker, period by period.
 *
 * A PERIOD THE RECORDING DOES NOT COVER WHOLE IS NOT DRAWN: « 30 derniers jours » over three days of records
 * would read as thirty. The last line, « depuis le … », says what the records hold and since when.
 *
 * @param tracker The tracker's configured name.
 * @param costs The totals, or undefined while their read has not landed or failed.
 * @returns The blocks; none while the totals are not held.
 */
export function countedBlocks(tracker: string, costs: RatioCosts | undefined): Blocks {
  if (costs === undefined) return [];
  const { since } = costs;
  if (since === null) return [{ type: "note", text: i18next.t("screens.trackers.counted.unrecorded") }];
  const lines: FactLine[] = costs.periods.flatMap((period) => {
    if (period.days !== null && period.startsAt === since) return [];
    return [{
      c: period.days === null
        // WITH ITS HOUR: the recording started in the course of a day, and « depuis le 26 » read as false of a torrent
        // taken that morning, before it (replayed on dev, 2026-12-26).
        ? i18next.t("screens.trackers.counted.since", { date: dayOf(since), time: timeOfDay(since) })
        : i18next.t("screens.trackers.counted.days", { count: period.days }),
      v: countedWords(period.trackers.find((one) => one.tracker === tracker)),
    }];
  });
  return [
    { type: "note", text: i18next.t("screens.trackers.counted.lead") },
    { type: "faits", lignes: lines },
  ];
}

/**
 * A yield, as the panel writes it: « 0,45 Gio par Gio gardé ».
 *
 * @param ratio The volume sent per volume kept.
 * @returns The yield in words.
 */
function yieldWords(ratio: number): string {
  return i18next.t("screens.torrents.yield.value", { ratio: written(ratio, 2) });
}

/**
 * What a torrent gave back for the room it takes: since its add, and over its last days.
 *
 * @param given The yield; undefined for a torrent no sweep has read.
 * @param shared Whether its files are another torrent's too: the room is then counted once for both.
 * @returns The blocks: the figures, and what they rest on.
 */
export function yieldBlocks(given: TorrentYield | undefined, shared: boolean): Blocks {
  const say = (key: string, values: Record<string, unknown> = {}) => i18next.t(`screens.torrents.yield.${key}`, values);
  if (given === undefined) return [{ type: "faits", lignes: [{ c: say("title"), v: say("notRead") }] }];
  const recent = given.recent;
  return [
    {
      type: "faits",
      lignes: [
        { c: say("sinceAdded"), v: yieldWords(given.ratio) },
        recent === null
          ? { c: say("recent"), v: say("tooFew") }
          : { c: say("recentDays", { count: Math.round(recent.days) }), v: yieldWords(recent.ratio) },
      ],
    },
    { type: "note", text: say(shared ? "basisShared" : "basis", { date: dayOf(given.sampledAt) }) },
  ];
}
