// The cross-seed's acts: cut one pair, search, upload or save a draft, delete a
// draft, exclude and undo — each moving every reader in the SAME call (L17 DESIGN § 2.3: « a mock that answers
// without moving certifies nothing »). And the media sheet's read of it (L18,
// demand C), answered from the same pairs.
//
// INVENTED, like its seed: no engine route answers any of these today.
import { DELETE, GET, POST, PUT, field, route } from "./shared";
import { mockState } from "../state";
import {
  ENGINE_KEY, crossSeedKey, crossSeedOfEntry, crossSeedState, nowSeconds, stopRunningOn, switchOf, uploadsKey,
} from "../cross-seed-state";
import { enabledKey, trackersState } from "../trackers-state";
import { draftPair, isDraftStatus, publishPair, publishedHash, sheetOf } from "../publication-state";
import { refused, type MockRoute, type Refusal } from "../router";
import { emit } from "../stream";
import type { components } from "../../contract/types";

type Schemas = components["schemas"];

// The states a search may be asked on (§ 17 point 1): nothing is offered the
// engine would refuse to act on. A stopped pair resumes by a search (§ 3.3).
const SEARCHABLE: ReadonlySet<string> = new Set(["noMatch", "error", "notSearched", "stopped"]);

// How long a queued search takes to end, on a real clock: long enough for a
// person to see « en file », short enough to be seen ending in the same visit.
export const SEARCH_MILLISECONDS = 4000;

// The seconds in a day: a spent quota starts again the next day.
const DAY_SECONDS = 86400;

// The event a search's outcome arrives by (F59, demand I).
const SEARCHED = "CrossSeedSearched";

// THE SAME TWO EVENTS a found cross-seed ends by, never a third (L23 § 1): an
// upload published, or refused.
const INJECTED = "CrossSeedInjected";
const REJECTED = "CrossSeedRejected";

// A draft saved, missing or deleted is neither injected for good nor rejected (K7 DESIGN § 2.13).
const DRAFT_CHANGED = "CrossSeedDraftChanged";

// The states an upload may be asked on (L23 § 1 clause 1): only where nothing
// already cross-seeds — never « stoppé », which a search resumes.
const UPLOADABLE: ReadonlySet<string> = new Set(["noMatch", "error", "notSearched"]);

const NO_TORRENT = "no origin torrent carries that hash";
const NO_PAIR = "that torrent has no cross-seed pair on that tracker";
const UNKNOWN_TRACKER = "no tracker carries that name";
const NOT_RUNNING = "that pair is not running: there is nothing to cut";
const NOT_SEARCHABLE = "a search is offered only on a pair with no match, in error, not yet searched or stopped, not excluded, its own tracker on and its switch on, its original complete";
const DUPLICATE = "a search is already queued for that pair";
const ENGINE_OFF = "the engine's own switch is off: it searches nothing";
const CLIENT_AWAY = "the download client does not answer";
const NOT_UPLOADABLE = "an upload is offered only on a pair with no match, in error or not yet searched, not excluded, its original active in the client, complete and seeding, its tracker on and its cross-seed and « accepte les uploads » switches on";
const DUPLICATE_UPLOAD = "an upload is already queued for that pair";
const ALREADY_PUBLISHED = "that tracker took the publication already";
const UNANSWERED = "the last publication had no answer: it is settled first";
const SHEET_CHANGED = "the digest sent is not the sheet's";
const NOTHING_TO_SETTLE = "no publication of that pair waits for that word";
const NO_ACT = "the request names no act: publication or draft";
const DRAFT_EXISTS = "that pair already holds a draft";
const NO_DRAFT = "that pair holds no draft";
const DRAFT_NOT_FOUND = "the tracker does not have that draft: the person is asked what became of it";
const BUSY = "that pair is being worked on";
const TRACKER_SILENT = "the tracker does not answer: nothing changed";

/**
 * Whether a tracker is itself on — read where `readTrackers` reads it, the
 * setting the roster's switch and Réglages write: off by the operator or down
 * (a failure switches it off), the engine searches and publishes nothing there.
 *
 * @param tracker The tracker's configured name.
 * @returns True while it is on.
 */
function trackerOn(tracker: string): boolean {
  return switchOf(enabledKey(tracker)) && trackersState().trackers.find((one) => one.name === tracker)?.disabled?.by !== "failure";
}

/**
 * Whether a name is a configured tracker's.
 *
 * @param tracker The name.
 * @returns True when the roster holds it.
 */
function configured(tracker: string): boolean {
  return trackersState().trackers.some((one) => one.name === tracker);
}

/**
 * One origin's cross-seed, or a refusal.
 *
 * @param infoHash The origin's hash.
 * @returns The torrent's cross-seed.
 */
function torrentOf(infoHash: string): Schemas["TorrentCrossSeed"] | undefined {
  return crossSeedState().torrents[infoHash];
}

/**
 * The origin a gesture is asked on, or the refusal the server would answer first:
 * the client away, then no such origin in it.
 *
 * @param infoHash The origin's hash.
 * @returns The torrent's cross-seed, or the refusal.
 */
function originFor(infoHash: string): Schemas["TorrentCrossSeed"] | Refusal {
  if (!trackersState().clientAvailable) return refused(503, CLIENT_AWAY, "download.client_unavailable");
  const torrent = torrentOf(infoHash);
  const held = trackersState().downloads.some((entry) => entry.infoHash === infoHash);
  return torrent === undefined || !held ? refused(404, NO_TORRENT, "download.not_found") : torrent;
}

/**
 * Removes one cross-seed's client entry WITHOUT its files, and closes its
 * running obligation « libérée » — never left reading in breach (M4).
 *
 * @param entryHash The cross-seed's own entry, or null when it has none drawn.
 * @returns The entries removed and the obligations released.
 */
function removeEntry(entryHash: string | null): { removed: string[]; released: string[] } {
  if (entryHash === null) return { removed: [], released: [] };
  const held = trackersState();
  const removed = held.downloads.some((entry) => entry.infoHash === entryHash) ? [entryHash] : [];
  held.downloads = held.downloads.filter((entry) => entry.infoHash !== entryHash);
  const released: string[] = [];
  for (const obligation of held.obligations) {
    if (obligation.infoHash !== entryHash || obligation.releasedAt !== null) continue;
    Object.assign(obligation, { releasedAt: nowSeconds(), releasedBy: "removedHere" });
    released.push(entryHash);
  }
  return { removed, released };
}

/**
 * Cuts one running pair: its entry out, its obligation released, the pair
 * stopped by removal and excluded — one call, every projection. An adopted or
 * shared entry stays, with its obligation.
 *
 * @param pair The pair, running.
 * @returns What left and what was released.
 */
function cutPair(pair: Schemas["CrossSeedPair"]): { removed: string[]; released: string[] } {
  const answer = removeEntry(pair.adopted || pair.entryShared ? null : pair.entryHash);
  Object.assign(pair, {
    state: "stopped", stoppedAt: nowSeconds(), stopCause: "removed", entryHash: null, adopted: false, entryShared: false,
    excluded: true,
  });
  return answer;
}

/**
 * What a switch write earns when its option stops the running pairs too: every
 * tracker whose `cross_seed` the write turns off has its running pairs stopped,
 * their entries out and their obligations released, in the SAME call.
 *
 * @param values The write, keyed `<file>:<key>`.
 */
export function stopRunningCrossSeeds(values: Record<string, unknown>): void {
  for (const tracker of trackersState().trackers) {
    if (values[crossSeedKey(tracker.name)] !== false) continue;
    for (const entryHash of stopRunningOn(tracker.name)) removeEntry(entryHash);
  }
}

/**
 * Ends a queued search: the pair takes its outcome and the stream says so.
 * Deterministic — a pair with no match still finds none, any other is injected.
 * An unanswered publication found is finished without asking the person (K7
 * DESIGN § 2.9); not found, it stays as it was. Any other pair takes the
 * search's answer: nothing of an earlier upload's refusal stays on it.
 *
 * @param state The layer's state the search was asked in.
 * @param pair The pair searched.
 * @param infoHash The origin's hash.
 */
function endSearch(state: object, pair: Schemas["CrossSeedPair"], infoHash: string): void {
  if (mockState() !== state || !pair.searching) return;
  const found = pair.state !== "noMatch";
  if (pair.publication?.status === "unanswered") {
    if (found) publishPair(infoHash, pair, "listed");
    pair.searching = false;
  } else {
    Object.assign(pair, found
      ? {
        state: "active", via: "search", reason: null, trackerReason: null, uploadIssue: null, waitReason: null,
        stoppedAt: null, stopCause: null,
      }
      : { state: "noMatch", via: null, reason: null, trackerReason: null, uploadIssue: null, candidate: null },
    { at: nowSeconds(), searching: false });
  }
  emit(SEARCHED, { info_hash: infoHash, tracker: pair.tracker, state: pair.state });
}

/**
 * Ends a queued upload: the pair takes the outcome the scenario chose — by
 * default taken, waiting for the tracker, a new entry on it reading « publié
 * par vous » (round 11 OPEN 5 = B) — and the stream says so by the SAME two
 * events. A DRAFT is kept, or left unfound when the tracker gave no answer
 * (§ 2.13: never a question of whether it was sent); refused, it ends as a
 * publication does.
 *
 * @param state The layer's state the upload was asked in.
 * @param pair The pair uploaded to.
 * @param infoHash The origin's hash.
 * @param act What was asked.
 */
function endUpload(state: object, pair: Schemas["CrossSeedPair"], infoHash: string, act: "publication" | "draft"): void {
  if (mockState() !== state || !pair.uploading) return;
  const outcome = crossSeedState().uploadOutcomes[`${infoHash}:${pair.tracker}`] ?? { reason: null };
  if (act === "draft" && (outcome.reason === null || outcome.reason === "unanswered")) {
    const status = outcome.reason === null ? "draft" : "draft_missing";
    draftPair(infoHash, pair, status);
    emit(DRAFT_CHANGED, { info_hash: infoHash, tracker: pair.tracker, status });
    return;
  }
  if (outcome.reason === null) {
    const entryHash = publishPair(infoHash, pair, "pending");
    emit(INJECTED, { info_hash: entryHash, tracker: pair.tracker, origin: infoHash });
    return;
  }
  if (outcome.reason === "unanswered") {
    publishPair(infoHash, pair, "unanswered");
    emit(REJECTED, { info_hash: infoHash, tracker: pair.tracker, reason: "publish_failed" });
    return;
  }
  Object.assign(pair, {
    state: "error", reason: outcome.reason, trackerReason: outcome.trackerReason, uploadIssue: outcome.uploadIssue,
    publication: null, via: "upload", candidate: null, waitReason: null, at: nowSeconds(), uploading: false,
  });
  emit(REJECTED, { info_hash: infoHash, tracker: pair.tracker, reason: outcome.reason });
}

/**
 * The origin and the pair a publication is asked on, or the refusal answered first.
 *
 * @param infoHash The origin's hash.
 * @param tracker The pair's tracker.
 * @returns The torrent's cross-seed and the pair, or the refusal.
 */
function pairFor(infoHash: string, tracker: string):
  { torrent: Schemas["TorrentCrossSeed"]; pair: Schemas["CrossSeedPair"] } | Refusal {
  const torrent = originFor(infoHash);
  if (!("pairs" in torrent)) return torrent;
  const pair = torrent.pairs.find((one) => one.tracker === tracker);
  return pair === undefined ? refused(404, NO_PAIR) : { torrent, pair };
}

/**
 * Takes a draft out: its torrent leaves the client without its files, the pair
 * is « sans correspondance » with nothing left of it, and both acts are offered
 * again.
 *
 * @param infoHash The origin's hash.
 * @param pair The pair, holding a draft.
 */
function dropDraft(infoHash: string, pair: Schemas["CrossSeedPair"]): void {
  removeEntry(publishedHash(infoHash, pair.tracker));
  Object.assign(pair, { publication: null, entryHash: null, at: nowSeconds() });
  emit(DRAFT_CHANGED, { info_hash: infoHash, tracker: pair.tracker, status: "deleted" });
}

/**
 * Settles an unanswered publication, or a draft, by the person's word: there, it
 * is finished; not there, its torrent leaves the client without its files and
 * the act is offered again.
 *
 * @param infoHash The origin's hash.
 * @param pair The pair, unanswered or holding a draft.
 * @param published Whether it is on the tracker's site.
 */
function settlePair(infoHash: string, pair: Schemas["CrossSeedPair"], published: boolean): void {
  if (published) {
    const entryHash = publishPair(infoHash, pair, "pending");
    emit(INJECTED, { info_hash: entryHash, tracker: pair.tracker, origin: infoHash });
    return;
  }
  if (isDraftStatus(pair.publication?.status)) {
    dropDraft(infoHash, pair);
    return;
  }
  removeEntry(pair.entryHash);
  Object.assign(pair, { publication: null, entryHash: null, at: nowSeconds() });
  emit(REJECTED, { info_hash: infoHash, tracker: pair.tracker, reason: "publish_failed" });
}

/**
 * The media sheet's cross-seed block: every origin torrent of one medium still
 * in the client, with its pairs — THE SAME PAIRS the downloads read folds onto
 * that origin's row (R-L17-b), never a second derivation.
 *
 * @param provider The provider the sheet is addressed by.
 * @param providerId The medium's identifier there.
 * @returns The medium's origins and their pairs.
 */
function mediaCrossSeed(provider: string, providerId: string, kind: string | null): Schemas["MediaCrossSeed"] {
  const torrents = trackersState().downloads
    .filter((entry) => entry.provenance === "downloaded" && String(entry.ids?.[provider] ?? "") === providerId
      // A FILM AND A SHOW CAN SHARE ONE NUMBER: the kind asked keeps the torrents of that one
      // (a download carries `movie`, `episode` or `season`: the last two are a show's).
      && (kind === null || (entry.kind === "movie") === (kind === "movie")))
    .flatMap((entry) => {
      const crossSeed = crossSeedOfEntry(entry);
      return crossSeed === null ? [] : [{
        infoHash: entry.infoHash, name: entry.name, tracker: entry.tracker,
        pairs: crossSeed.pairs, titleExcluded: crossSeed.titleExcluded,
      }];
    });
  return { torrents, clientOff: false };
}

/** Every route this subject answers. */
export function crossSeedRoutes(): MockRoute[] {
  return [
    route("readMediaCrossSeed", GET, "/media/{provider}/{providerId}/cross-seed",
          // A CLIENT SWITCHED OFF is a state the read serves (200, `clientOff`); only an outage is refused.
          (request) => trackersState().clientOff
            ? { torrents: [], clientOff: true }
            : trackersState().clientAvailable
            ? mediaCrossSeed(request.parameters.provider, request.parameters.providerId,
                request.query.get("kind") === "movie" || request.query.get("kind") === "show" ? request.query.get("kind") : null)
            : refused(503, CLIENT_AWAY, "download.client_unavailable")),
    route("cutCrossSeed", POST, "/torrents/{infoHash}/cross-seed/{tracker}/cut", (request) => {
      const torrent = originFor(request.parameters.infoHash);
      if (!("pairs" in torrent)) return torrent;
      const pair = torrent.pairs.find((one) => one.tracker === request.parameters.tracker);
      if (pair?.state !== "active") return refused(409, NOT_RUNNING, "cross_seed.not_running");
      return cutPair(pair);
    }),
    route("searchCrossSeed", POST, "/torrents/{infoHash}/cross-seed/search", (request) => {
      const infoHash = request.parameters.infoHash;
      const torrent = originFor(infoHash);
      if (!("pairs" in torrent)) return torrent;
      const tracker = field(request.body, "tracker");
      // A TRACKER NOTHING HOLDS is refused first, the engine off or not.
      if (typeof tracker === "string" && !configured(tracker) && !torrent.pairs.some((one) => one.tracker === tracker)) {
        return refused(400, UNKNOWN_TRACKER, "request.invalid");
      }
      // THE ENGINE OFF SEARCHES NOTHING, asked by hand or not (M6).
      if (!switchOf(ENGINE_KEY)) return refused(409, ENGINE_OFF, "cross_seed.engine_off");
      // THE ENGINE SEARCHES NOTHING FOR AN ORIGIN STILL DOWNLOADING.
      const complete = trackersState().downloads.some((entry) => entry.infoHash === infoHash && entry.progress >= 1);
      const asked = typeof tracker === "string" ? torrent.pairs.filter((one) => one.tracker === tracker) : torrent.pairs;
      // A SECOND ASK ON A PAIR ALREADY SEARCHING is a duplicate (DOIT-4).
      const duplicate = refused(409, DUPLICATE, "cross_seed.duplicate");
      if (asked.some((one) => one.searching) && typeof tracker === "string") return duplicate;
      // NOTHING IS OFFERED THE ENGINE WOULD REFUSE (§ 17 point 1): a tracker off or
      // down, or whose own cross-seed switch is off, searches nothing there, whatever the pair's state.
      const pairs = asked.filter((one) => SEARCHABLE.has(one.state) && !one.excluded && !one.searching
        && !torrent.titleExcluded && complete && trackerOn(one.tracker) && switchOf(crossSeedKey(one.tracker))
        // A PAIR HOLDING A DRAFT IS NOT SEARCHED: it would spend quota for nothing.
        && !isDraftStatus(one.publication?.status));
      // WITH NO TRACKER NAMED, only the pairs not already asked are asked: none left is a duplicate.
      if (pairs.length === 0) {
        return asked.some((one) => one.searching) ? duplicate : refused(409, NOT_SEARCHABLE, "cross_seed.not_searchable");
      }
      const held = crossSeedState();
      held.searches.push({ infoHash, tracker: typeof tracker === "string" ? tracker : null });
      // THE QUOTA IS THE ENGINE'S: spent, the search waits for the next day — still « en file ».
      const spent = held.quota.used >= held.quota.perDay;
      held.quota.used += 1;
      const state = mockState();
      for (const pair of pairs) {
        pair.searching = true;
        if (!spent) setTimeout(() => endSearch(state, pair, infoHash), SEARCH_MILLISECONDS);
      }
      return { queued: true, trackers: pairs.map((one) => one.tracker), startsAt: spent ? nowSeconds() + DAY_SECONDS : null };
    }),
    route("readCrossSeedUpload", GET, "/torrents/{infoHash}/cross-seed/{tracker}/upload", (request) => {
      const { infoHash, tracker } = request.parameters;
      const asked = pairFor(infoHash, tracker);
      if (!("pair" in asked)) return asked;
      const entry = trackersState().downloads.find((one) => one.infoHash === infoHash)!;
      return sheetOf(entry, tracker);
    }),
    route("uploadCrossSeed", POST, "/torrents/{infoHash}/cross-seed/{tracker}/upload", (request) => {
      const { infoHash, tracker } = request.parameters;
      const asked = pairFor(infoHash, tracker);
      if (!("pair" in asked)) return asked;
      const { torrent, pair } = asked;
      // NO DEFAULT ACT: a request that does not say is refused, never published (K7-G13).
      const act = field(request.body, "act");
      if (act !== "publication" && act !== "draft") return refused(400, NO_ACT, "request.invalid");
      // A SECOND ASK ON A PAIR ALREADY UPLOADING is a duplicate (DOIT-4).
      if (pair.uploading) return refused(409, DUPLICATE_UPLOAD, "cross_seed.duplicate");
      if (!switchOf(ENGINE_KEY)) return refused(409, ENGINE_OFF, "cross_seed.engine_off");
      // NEVER TWICE: a draft or an unanswered one is settled first, a taken one has nothing left to send.
      if (isDraftStatus(pair.publication?.status)) return refused(409, DRAFT_EXISTS, "cross_seed.draft_exists");
      if (pair.publication?.status === "unanswered") return refused(409, UNANSWERED, "cross_seed.unanswered");
      if (pair.publication !== null && pair.state !== "error") {
        return refused(409, ALREADY_PUBLISHED, "cross_seed.already_published");
      }
      // ONLY A TORRENT ACTIVE IN THE CLIENT, COMPLETE AND SEEDING (round 11 OPEN 1 = A).
      const entry = trackersState().downloads.find((one) => one.infoHash === infoHash)!;
      const seeding = entry.progress >= 1 && entry.state === "seeding";
      // NOTHING OFFERED THE ENGINE WOULD REFUSE (§ 17 point 1): the tracker itself
      // on — neither off nor down — and both of its switches on, its cross-seed and its « accepte les uploads ».
      const uploadable = UPLOADABLE.has(pair.state) && !pair.excluded && !pair.searching && !torrent.titleExcluded
        && seeding && trackerOn(tracker) && switchOf(crossSeedKey(tracker)) && switchOf(uploadsKey(tracker))
        // A DRAFT IS ASKED OF A TRACKER THAT KEEPS THEM, and of no other.
        && (act === "publication" || sheetOf(entry, tracker).drafts);
      if (!uploadable) return refused(409, NOT_UPLOADABLE, "cross_seed.not_uploadable");
      // WHAT IS PUBLISHED IS WHAT WAS READ: the digest is the sheet's, or nothing is queued.
      if (field(request.body, "sheet") !== sheetOf(entry, tracker).digest) {
        return refused(409, SHEET_CHANGED, "cross_seed.sheet_changed");
      }
      crossSeedState().uploads.push({ infoHash, tracker, act });
      pair.uploading = true;
      const state = mockState();
      setTimeout(() => endUpload(state, pair, infoHash, act), SEARCH_MILLISECONDS);
      return { queued: true, tracker };
    }),
    route("settleCrossSeedUpload", PUT, "/torrents/{infoHash}/cross-seed/{tracker}/upload/outcome", (request) => {
      const { infoHash, tracker } = request.parameters;
      const asked = pairFor(infoHash, tracker);
      if (!("pair" in asked)) return asked;
      const status = asked.pair.publication?.status;
      const published = field(request.body, "published") === true;
      // A DRAFT STILL LISTED CAN ONLY HAVE BEEN PUBLISHED: deleting it is `discardCrossSeedDraft`'s.
      if (!(status === "unanswered" || status === "draft_missing" || (status === "draft" && published))) {
        return refused(409, NOTHING_TO_SETTLE, "cross_seed.not_uploadable");
      }
      settlePair(infoHash, asked.pair, published);
      return { tracker, published };
    }),
    route("discardCrossSeedDraft", DELETE, "/torrents/{infoHash}/cross-seed/{tracker}/upload/draft", (request) => {
      const { infoHash, tracker } = request.parameters;
      const asked = pairFor(infoHash, tracker);
      if (!("pair" in asked)) return asked;
      const { pair } = asked;
      // NEITHER THE ENGINE NOR A SWITCH STOPS IT: it only undoes.
      if (pair.uploading) return refused(409, BUSY, "cross_seed.duplicate");
      if (pair.publication?.status === "draft_missing") {
        return refused(409, DRAFT_NOT_FOUND, "cross_seed.draft_missing");
      }
      if (pair.publication?.status !== "draft") return refused(409, NO_DRAFT, "cross_seed.no_draft");
      if (trackersState().trackers.find((one) => one.name === tracker)?.disabled?.by === "failure") {
        return refused(503, TRACKER_SILENT, "cross_seed.tracker_unavailable");
      }
      dropDraft(infoHash, pair);
      return { tracker };
    }),
    route("writeCrossSeedExclusion", PUT, "/torrents/{infoHash}/cross-seed/exclusions", (request) => {
      const infoHash = request.parameters.infoHash;
      const torrent = originFor(infoHash);
      if (!("pairs" in torrent)) return torrent;
      const tracker = field(request.body, "tracker");
      if (typeof tracker === "string") {
        const pair = torrent.pairs.find((one) => one.tracker === tracker);
        // A CONFIGURED TRACKER IS EXCLUDABLE WITH NO PAIR; a name nothing holds is not.
        if (pair === undefined && !configured(tracker)) return refused(400, UNKNOWN_TRACKER, "request.invalid");
        if (pair !== undefined) pair.excluded = true;
        return { infoHash, tracker, excluded: true };
      }
      // « NE PLUS PARTAGER CE TITRE »: every running pair cut, every pair and the title excluded.
      for (const pair of torrent.pairs) {
        if (pair.state === "active") cutPair(pair);
        pair.excluded = true;
      }
      torrent.titleExcluded = true;
      return { infoHash, tracker: null, excluded: true };
    }),
    route("undoCrossSeedExclusion", DELETE, "/torrents/{infoHash}/cross-seed/exclusions", (request) => {
      const infoHash = request.parameters.infoHash;
      const torrent = originFor(infoHash);
      if (!("pairs" in torrent)) return torrent;
      const tracker = field(request.body, "tracker");
      if (typeof tracker === "string") {
        const pair = torrent.pairs.find((one) => one.tracker === tracker);
        // AN UNDO WITH NOTHING TO LIFT is not refused.
        if (pair !== undefined) pair.excluded = false;
        return { infoHash, tracker, excluded: torrent.titleExcluded };
      }
      torrent.titleExcluded = false;
      for (const pair of torrent.pairs) pair.excluded = false;
      return { infoHash, tracker: null, excluded: false };
    }),
  ];
}
