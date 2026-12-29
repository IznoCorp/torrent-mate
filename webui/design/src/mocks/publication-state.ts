// What the layer holds of a publication (K7): the sheet it would send, the torrent
// it adds to the client, and where a sent one stands — waiting, listed, left
// without an answer, or a draft the tracker keeps or no longer lists.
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

/** What one fills in on the site, so that its absence stops no draft (O-4 = A); the title is edited there. */
const FILLED_ON_THE_SITE: ReadonlySet<Schemas["UploadIssue"]> = new Set([
  "category_unknown", "language_unknown", "quality_unknown", "audio_codec_unknown",
]);

const DRAFT_TRACKERS: ReadonlySet<string> = new Set(CROSS_SEED.draftTrackers);

/**
 * Whether a status is a draft's: kept by the tracker, or no longer in its list.
 *
 * @param status A publication's status, or none.
 * @returns True for the two.
 */
export function isDraftStatus(status: Status | undefined): boolean {
  return status === "draft" || status === "draft_missing";
}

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
    mediainfo: filled(written.mediainfo),
    description: filled(written.description),
    files,
    totalSize: files.reduce((sum, file) => sum + file.size, 0),
    issues,
    ...Object.assign({}, ...issues.map((issue) => UNFILLED[issue] ?? {})),
  };
  return {
    ...drawn,
    digest: digestOf(JSON.stringify(drawn)),
    // THE DRAFT IS SAID BESIDE THE SHEET, never part of what would be sent.
    drafts: DRAFT_TRACKERS.has(tracker) && !issues.includes("tracker_unsupported"),
    draftIssues: issues.filter((issue) => !FILLED_ON_THE_SITE.has(issue)),
  };
}

/**
 * The hash of the torrent an upload publishes: the engine builds a new one, so
 * the layer derives it — deterministic, never the origin's own.
 *
 * @param infoHash The origin's hash.
 * @param tracker The tracker it is published on.
 * @returns A hash of the same length.
 */
export function publishedHash(infoHash: string, tracker: string): string {
  return digestOf(tracker) + infoHash.slice(8);
}

/**
 * Adds the published torrent's own entry to the client, on its tracker, reading
 * « publié par vous » (round 11 OPEN 5 = B), « Brouillon » (K7-G18), or the
 * cross-seed it is while no answer says the tracker took it (K7 DESIGN § 2.10).
 * Added once; a draft published keeps its entry, which takes the new mark.
 *
 * @param infoHash The origin's hash.
 * @param tracker The tracker it is published on.
 * @param provenance The mark it wears.
 * @returns The entry's hash, or null when the client no longer holds the origin.
 */
function addPublishedEntry(
  infoHash: string, tracker: string, provenance: "published" | "draft" | "crossSeed",
): string | null {
  const held = trackersState();
  const origin = held.downloads.find((entry) => entry.infoHash === infoHash);
  if (origin === undefined) return null;
  const entryHash = publishedHash(infoHash, tracker);
  const added = held.downloads.find((entry) => entry.infoHash === entryHash);
  if (added !== undefined) added.provenance = provenance;
  else {
    held.downloads.push({
      ...structuredClone(origin), infoHash: entryHash, tracker, provenance, ratio: 0,
      // A PUBLISHED COPY IS DEFERRED BY NOTHING: the deferral is its origin's, never inherited.
      deadline: null, deferral: null, addedAt: nowSeconds(), uploadedBytes: 0, downloadedBytes: 0,
      // ITS OBLIGATION IS NOT WRITTEN YET: owed, undated — never read as nothing owed.
      deadlineState: "owedUndated", rulesTracker: null,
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
export function publishPair(
  infoHash: string, pair: Schemas["CrossSeedPair"], status: Exclude<Status, "draft" | "draft_missing">,
): string | null {
  const unanswered = status === "unanswered";
  const entryHash = addPublishedEntry(infoHash, pair.tracker, unanswered ? "crossSeed" : "published");
  const at = nowSeconds();
  Object.assign(pair, {
    state: unanswered ? "error" : "active", reason: unanswered ? "publish_failed" : null, trackerReason: null,
    uploadIssue: null,
    publication: {
      status, sentAt: pair.publication?.sentAt ?? at,
      draftAt: pair.publication?.draftAt ?? null, draftUrl: pair.publication?.draftUrl ?? null,
      discardable: false, correctedSince: false,
    },
    via: "upload",
    candidate: null, waitReason: null, stoppedAt: null, stopCause: null, entryHash, excluded: false, at,
    uploading: false,
  });
  return entryHash;
}

/**
 * Moves a pair to a draft: « sans correspondance » with the draft's line, no
 * obligation and no failure, its torrent sharing in the client (K7 DESIGN § 2.13).
 *
 * @param infoHash The origin's hash.
 * @param pair The pair.
 * @param status Kept by the tracker, or no longer in its list.
 * @param discardable Whether the draft's id is recorded; false for one the list found by its title alone (K7 P14 F1).
 */
export function draftPair(
  infoHash: string, pair: Schemas["CrossSeedPair"], status: "draft" | "draft_missing", discardable = true,
): void {
  addPublishedEntry(infoHash, pair.tracker, "draft");
  const at = nowSeconds();
  const draftAt = pair.publication?.draftAt ?? at;
  Object.assign(pair, {
    state: "noMatch", reason: null, trackerReason: null, uploadIssue: null,
    publication: {
      status, sentAt: status === "draft" ? null : at, draftAt,
      draftUrl: CROSS_SEED.draftUrl.replace("{tracker}", pair.tracker), discardable, correctedSince: false,
    },
    via: null, candidate: null, waitReason: null, stoppedAt: null, stopCause: null, entryHash: null, at: draftAt,
    uploading: false,
  });
}

/** The dial a test turns to reach a publication no verb produces at once. */
export type PublicationDials = {
  posePublication: (infoHash: string, tracker: string, status: Status, discardable?: boolean) => void;
};

/** That dial. */
export const publicationDials: PublicationDials = {
  // A DERIVATION, SHOWN AS ONE: a publication waiting, listed or unanswered, or a draft, its torrent in the client.
  posePublication: (infoHash, tracker, status, discardable = true) => {
    const pair = crossSeedState().torrents[infoHash]?.pairs.find((one) => one.tracker === tracker);
    if (pair === undefined) return;
    if (status === "draft" || status === "draft_missing") draftPair(infoHash, pair, status, discardable);
    else publishPair(infoHash, pair, status);
  },
};
