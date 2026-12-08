// What the layer holds of a publication (K7): the sheet it would send, the torrent
// it adds to the client, and where a sent one stands — waiting, listed or left
// without an answer.
//
// APART FROM THE PAIRS' SUBJECT because it writes the client's entries too, which
// the pairs' module may not import: the trackers' subject already imports it.
//
// INVENTED, like the rest of the cross-seed: no engine route answers any of this.
import CROSS_SEED from "./seeds/cross-seed.json" with { type: "json" };
import { crossSeedState, nowSeconds } from "./cross-seed-state";
import { trackersState } from "./trackers-state";
import type { components } from "../contract/types";

type Schemas = components["schemas"];
type Status = Schemas["CrossSeedPublication"]["status"];

// THE SHEET'S INVENTED FIGURES: a film's size and its information file's.
const FILM_BYTES = 4_294_967_296;
const NFO_BYTES = 6_144;

/** The fields each issue leaves unfilled: a doubt is an issue, never a default (K7 DESIGN T-11). */
const UNFILLED: Partial<Record<Schemas["UploadIssue"], Partial<Schemas["PublicationSheet"]>>> = {
  medium_unidentified: { category: null, description: null },
  category_unknown: { category: null },
  language_unknown: { language: null },
  quality_unknown: { quality: null },
  tracker_unsupported: { category: null, language: null, quality: null, description: null },
};

/**
 * A short stable hash of a text — the layer's stand-in for the sheet's digest.
 *
 * @param text What is hashed.
 * @returns Eight hexadecimal digits.
 */
function digestOf(text: string): string {
  const sum = [...text].reduce((held, letter) => (held * 31 + (letter.codePointAt(0) ?? 0)) % 0xffffffff, 7);
  return sum.toString(16).padStart(8, "0");
}

/**
 * What publishing one origin on one tracker would send.
 *
 * @param origin The origin's entry: its release name.
 * @param tracker The tracker.
 * @returns The sheet, its digest and the issues a dial posed on the pair.
 */
export function sheetOf(origin: { infoHash: string; name: string }, tracker: string): Schemas["PublicationSheet"] {
  const issues = crossSeedState().sheetIssues[`${origin.infoHash}:${tracker}`] ?? [];
  const files = [
    { name: `${origin.name}/${origin.name}.mkv`, size: FILM_BYTES },
    { name: `${origin.name}/${origin.name}.nfo`, size: NFO_BYTES },
  ];
  const written = CROSS_SEED.publicationSheet;
  // THE INVENTED TEXT IS THE SEED'S: `{name}` and `{title}` take the origin's own.
  const filled = (lines: string[]) => lines.join("\n")
    .replaceAll("{name}", origin.name).replaceAll("{title}", origin.name.replaceAll(".", " "));
  const drawn = {
    tracker,
    title: origin.name,
    category: written.category,
    language: written.language,
    quality: written.quality,
    nfo: filled(written.nfo),
    description: filled(written.description),
    files,
    totalSize: files.reduce((sum, file) => sum + file.size, 0),
    issues,
    ...Object.assign({}, ...issues.map((issue) => UNFILLED[issue] ?? {})),
  };
  return { ...drawn, digest: digestOf(JSON.stringify(drawn)) };
}

/**
 * The hash of the torrent an upload publishes: the engine builds a new one, so
 * the layer derives it — deterministic, never the origin's own.
 *
 * @param infoHash The origin's hash.
 * @param tracker The tracker it is published on.
 * @returns A hash of the same length.
 */
function publishedHash(infoHash: string, tracker: string): string {
  return digestOf(tracker) + infoHash.slice(8);
}

/**
 * Adds the published torrent's own entry to the client, on its tracker, reading
 * « publié par vous » (round 11 OPEN 5 = B). Added once.
 *
 * @param infoHash The origin's hash.
 * @param tracker The tracker it is published on.
 * @returns The entry's hash, or null when the client no longer holds the origin.
 */
function addPublishedEntry(infoHash: string, tracker: string): string | null {
  const held = trackersState();
  const origin = held.downloads.find((entry) => entry.infoHash === infoHash);
  if (origin === undefined) return null;
  const entryHash = publishedHash(infoHash, tracker);
  if (!held.downloads.some((entry) => entry.infoHash === entryHash)) {
    held.downloads.push({
      ...structuredClone(origin), infoHash: entryHash, tracker, provenance: "published", ratio: 0,
      // A PUBLISHED COPY IS DEFERRED BY NOTHING: the deferral is its origin's, never inherited.
      deadline: null, deferral: null, addedAt: nowSeconds(), uploadedBytes: 0, downloadedBytes: 0,
      downloadRate: null, uploadRate: null,
    });
  }
  return entryHash;
}

/**
 * Moves a pair to a publication that may be online: taken and waiting, seen in
 * the tracker's list, or left without an answer — its torrent sharing either way.
 *
 * @param infoHash The origin's hash.
 * @param pair The pair.
 * @param status Which of the three.
 * @returns The published torrent's own entry, or null.
 */
export function publishPair(infoHash: string, pair: Schemas["CrossSeedPair"], status: Status): string | null {
  const entryHash = addPublishedEntry(infoHash, pair.tracker);
  const at = nowSeconds();
  const unanswered = status === "unanswered";
  Object.assign(pair, {
    state: unanswered ? "error" : "active", reason: unanswered ? "publish_failed" : null, trackerReason: null,
    uploadIssue: null, publication: { status, sentAt: pair.publication?.sentAt ?? at }, via: "upload",
    candidate: null, waitReason: null, stoppedAt: null, stopCause: null, entryHash, excluded: false, at,
    uploading: false,
  });
  return entryHash;
}

/** The dial a named state turns to reach a publication no verb produces at once. */
export type PublicationDials = {
  posePublication: (infoHash: string, tracker: string, status: Status) => void;
};

/** That dial. */
export const publicationDials: PublicationDials = {
  // A DERIVATION, SHOWN AS ONE: a publication waiting, listed or unanswered, its torrent in the client.
  posePublication: (infoHash, tracker, status) => {
    const pair = crossSeedState().torrents[infoHash]?.pairs.find((one) => one.tracker === tracker);
    if (pair !== undefined) publishPair(infoHash, pair, status);
  },
};
