// What the layer answers of the ratio module's measures (form B): INVENTED figures,
// no account's. The hashes are the layer's own entries', so a torrent's panel finds
// its cost and its yield; every case the interface words has one: a counted grab,
// a freeleech one, an unknown one, a history too short, a torrent never read.
import type { components } from "../contract/types";
import { nowSeconds } from "./cross-seed-state";

type Schemas = components["schemas"];

const GIB = 1024 ** 3;
const DAY = 86400;

// How long ago the layer's grabs started to be recorded: past the seven days, short of the thirty.
const RECORDED_DAYS = 12;

/** The factor each entry was taken at; an entry absent was taken before the recording, its cost unknown. */
const TAKEN_AT: Record<string, number> = {
  "66e23ab395c438b7db4f7c855bd451d8bb1f0046": 1,
  "e5c6f4e9bc5d619c15aa476ec0e278f2267bf0bb": 0.5,
  "c44e8cd75bec37a8337175c6580e85d4e2079da3": 1,
};

/** What each entry sent per volume kept, since its add and over its last days; null, too few readings. */
const YIELDS: Record<string, { tracker: string; ratio: number; recent: number | null }> = {
  "66e23ab395c438b7db4f7c855bd451d8bb1f0046": { tracker: "c411", ratio: 0.42, recent: 0.05 },
  "e5c6f4e9bc5d619c15aa476ec0e278f2267bf0bb": { tracker: "c411", ratio: 1.31, recent: 0.22 },
  "7c1e0b2f95c438b7db4f7c855bd451d8bb1f0046": { tracker: "draupnirr.xyz", ratio: 0.12, recent: null },
};

/**
 * A release's cost, computed as the server does.
 *
 * @param sizeBytes The release's size.
 * @param downloadFactor The share of it counted, null when nothing says it.
 * @returns The cost, null where the factor is.
 */
export function ratioCostOf(sizeBytes: number, downloadFactor: number | null): Schemas["RatioCost"] {
  return {
    sizeBytes, downloadFactor,
    costBytes: downloadFactor === null ? null : Math.round(sizeBytes * downloadFactor),
  };
}

/**
 * What taking a client's entry cost.
 *
 * @param entry The entry.
 * @returns Its cost; null for an entry no grab of the application took.
 */
export function ratioCostOfEntry(entry: Pick<Schemas["Download"], "infoHash" | "sizeBytes" | "provenance">): Schemas["RatioCost"] | null {
  if (entry.provenance === "crossSeed") return null;
  return ratioCostOf(entry.sizeBytes, TAKEN_AT[entry.infoHash] ?? null);
}

/**
 * The counted downloads, by period.
 *
 * @returns The totals: seven whole days, a thirty the recording cuts short, and everything recorded.
 */
export function ratioCosts(): Schemas["RatioCosts"] {
  const since = nowSeconds() - RECORDED_DAYS * DAY;
  const recorded: Schemas["CountedDownload"][] = [
    { tracker: "c411", grabs: 5, takenBytes: 21 * GIB, countedBytes: 12.4 * GIB, unknownGrabs: 1 },
    { tracker: "draupnirr.xyz", grabs: 1, takenBytes: 3 * GIB, countedBytes: 3 * GIB, unknownGrabs: 0 },
  ].map((one) => ({ ...one, countedBytes: Math.round(one.countedBytes) }));
  return {
    since,
    periods: [
      {
        days: 7, startsAt: nowSeconds() - 7 * DAY,
        trackers: [{ tracker: "c411", grabs: 2, takenBytes: 9 * GIB, countedBytes: 5 * GIB, unknownGrabs: 0 }],
      },
      { days: 30, startsAt: since, trackers: recorded },
      { days: null, startsAt: since, trackers: recorded },
    ],
  };
}

/**
 * The yields of the layer's entries.
 *
 * @param sizes Each entry's size, by hash.
 * @returns One per entry a sweep read.
 */
export function torrentYields(sizes: ReadonlyMap<string, number>): Schemas["TorrentYield"][] {
  return Object.entries(YIELDS).flatMap(([infoHash, given]) => {
    const sizeBytes = sizes.get(infoHash);
    if (sizeBytes === undefined) return [];
    return [{
      infoHash, tracker: given.tracker, sizeBytes,
      uploadedBytes: Math.round(sizeBytes * given.ratio), ratio: given.ratio,
      addedAt: nowSeconds() - RECORDED_DAYS * DAY, sampledAt: nowSeconds(),
      recent: given.recent === null ? null
        : { days: 7, uploadedBytes: Math.round(sizeBytes * given.recent), ratio: given.recent },
    }];
  });
}
