// The ratio, tracker by tracker: the configured trackers as their own subject,
// the download client's entries one per tracker they run on, and the seeding
// obligations those entries owe.
import { DELETE, GET, POST, field, route } from "./shared";
import { mockState } from "../state";
import { alertThresholdKey, enabledKey, trackersState } from "../trackers-state";
import { crossSeedOfEntry, crossSeedOrigin, isCrossSeedCopy, crossSeedState, trackerCrossSeed } from "../cross-seed-state";
import { refused, type MockRoute } from "../router";
import { ledgerOf } from "../tracker-ledger";
import { previewOf } from "./ranking";
import { ratioCostOfEntry, ratioCosts, torrentYields } from "../ratio-measures";
import { emit } from "../stream";
import type { components } from "../../contract/types";

type Schemas = components["schemas"];

// Why « Vu » is refused: the tracker holds no broken obligation on that torrent.
const NO_BROKEN_OBLIGATION = "no broken obligation of that tracker is owed on that torrent";

// Why a ledger is refused: the configuration names no such tracker.
const NO_SUCH_TRACKER = "the configuration names no such tracker";

// Why a removal is refused: the client holds no entry on that hash.
const NO_SUCH_ENTRY = "the download client holds no entry with that hash";

// Why a pass or a take is refused: RWK is off, no tracker is on, or the pass holds no such candidate.
const RATIO_OFF = "rwk.mode is off";
const NO_RATIO_TRACKER = "no tracker of RWK is switched on";
const NO_SUCH_CANDIDATE = "the last pass holds no such candidate";

// The event a pass or a take says its results moved with.
const RATIO_PASS_CHANGED = "RatioPassChanged";

// The trackers RWK knows, in the order it searches them.
const RATIO_TRACKERS = ["c411", "v3x", "draupnirr"] as const;

// The bytes in a GiB, the unit RWK's sizes are set in.
const GIBIBYTE = 1024 ** 3;

// The free space the layer gives RWK's disk, invented.
const FREE_SPACE = 820 * GIBIBYTE;

// The milliseconds in a second: a removal is dated in Unix-epoch seconds.
const MILLISECONDS_PER_SECOND = 1000;

/**
 * The alert threshold the settings hold for one tracker.
 *
 * @param tracker The tracker's configured name.
 * @returns The threshold, or null when no setting names one.
 */
function alertThresholdOf(tracker: string): number | null {
  // READ WHERE THE SETTINGS WRITE PUTS IT, rather than from a second copy
  // that could disagree with what the settings page shows.
  const key = alertThresholdKey(tracker);
  const setting = mockState()
    .settings.flatMap((topic) => topic.settings)
    .find((candidate) => candidate.key === key);
  return typeof setting?.raw === "number" ? setting.raw : null;
}

/**
 * What the settings hold for one key.
 *
 * @param key The setting's key.
 * @returns Its raw value, or undefined when no setting has the key.
 */
function settingRaw(key: string): unknown {
  return mockState().settings.flatMap((topic) => topic.settings).find((one) => one.key === key)?.raw;
}

/**
 * Whether the settings hold one tracker switched on.
 *
 * @param tracker The tracker's configured name.
 * @returns The setting's value, or true when no setting names the tracker.
 */
function enabledOf(tracker: string): boolean {
  // READ WHERE THE SETTINGS WRITE PUTS IT: the roster's switch and Réglages
  // write the same key, so the two cannot disagree.
  const key = enabledKey(tracker);
  const setting = mockState()
    .settings.flatMap((topic) => topic.settings)
    .find((candidate) => candidate.key === key);
  return typeof setting?.raw === "boolean" ? setting.raw : true;
}

/**
 * Why a tracker is off: its failure when one holds, the operator's choice otherwise.
 *
 * A FAILURE HOLDS WHATEVER THE SETTING READS, as v1 answers it: the engine
 * switches a tracker off without writing `enabled`.
 *
 * @param tracker The tracker as the layer holds it.
 * @param enabled Whether its setting is on.
 * @returns Null while it is on.
 */
function disabledOf(
  tracker: Omit<Schemas["Tracker"], "crossSeed" | "ratioUnknownReason">,
  enabled: boolean,
): Schemas["Tracker"]["disabled"] {
  if (tracker.disabled?.by === "failure" || tracker.disabled?.by === "noClient") return tracker.disabled;
  if (enabled) return null;
  return { by: "operator", reason: null, since: null };
}

/**
 * Why a tracker's ratio is unknown, as the server derives it from what it holds (`trackers/roster.py`).
 *
 * @param tracker The tracker as the layer holds it.
 * @param disabled Whether it is switched off, by the operator or by a failure.
 * @returns Null while its ratio is known; `switchedOff` for an account never read of a tracker that is off,
 *   `notReadYet` for one that is on, `notPublished` for volumes with no ratio.
 */
function ratioUnknownReasonOf(
  tracker: Omit<Schemas["Tracker"], "crossSeed" | "ratioUnknownReason">,
  disabled: Schemas["Tracker"]["disabled"],
): Schemas["Tracker"]["ratioUnknownReason"] {
  const figures = tracker.figures;
  if (figures === null) return trackersState().ratioReasons[tracker.name] ?? (disabled === null ? "notReadYet" : "switchedOff");
  return figures.ratio === null && !figures.ratioInfinite ? "notPublished" : null;
}

// The engine's probe code for each kind of failure the layer holds.
const PROBE_REASONS = { identifierRefused: "key_refused", unreachable: "no_answer", other: "api_error" } as const;

/**
 * Why a write would not switch a tracker back on, as the engine answers it by code.
 *
 * @param edits The write's keys and values.
 * @returns The first tracker the write switches on while it still fails, and why; or null.
 */
export function activationRefusal(edits: Record<string, unknown>): { tracker: string; reason: string } | null {
  for (const tracker of trackersState().trackers) {
    if (edits[enabledKey(tracker.name)] === true && tracker.disabled?.by === "failure") {
      return { tracker: tracker.name, reason: PROBE_REASONS[tracker.disabled.reason ?? "other"] };
    }
  }
  return null;
}

/**
 * RWK's room, its bounds read from the settings the layer holds.
 *
 * @returns The answer; a client that does not answer leaves what is taken unknown.
 */
function ratioKeeper(): Schemas["RatioKeeper"] {
  const held = trackersState();
  const taken = held.downloads.filter((entry) => entry.provenance === "ratio")
    .reduce((sum, entry) => sum + entry.sizeBytes, 0);
  const bytesOf = (key: string): number => Number(settingRaw(`rwk.${key}`)) * GIBIBYTE;
  const folder = settingRaw("rwk.download_dir");
  const folderSet = typeof folder === "string" && folder !== "";
  return {
    clientAvailable: held.clientAvailable, clientOff: held.clientOff, tag: "rwk-preprod",
    ceilingBytes: bytesOf("disk_ceiling_gb"), usedBytes: held.clientAvailable ? taken : null,
    othersBytes: held.clientAvailable ? 0 : null, freeSpaceFloorBytes: bytesOf("free_space_floor_gb"),
    freeSpaceBytes: folderSet ? FREE_SPACE : null, folderSet,
    mode: ratioMode(), trackers: ratioTrackerSettings(), engineRunning: true,
  };
}

/**
 * RWK's mode, as the settings hold it.
 *
 * @returns `off` when no setting says otherwise.
 */
function ratioMode(): Schemas["RwkMode"] {
  const mode = settingRaw("rwk.mode");
  return mode === "trial" || mode === "on" ? mode : "off";
}

/**
 * Each tracker's RWK settings, and what the layer's pass took from it.
 *
 * @returns One per tracker RWK knows.
 */
function ratioTrackerSettings(): Schemas["RwkTrackerSetting"][] {
  const candidates = trackersState().ratioPass?.candidates ?? [];
  return RATIO_TRACKERS.map((name) => ({
    name,
    enabled: settingRaw(`rwk.trackers.${name}.enabled`) === true,
    batch: Number(settingRaw(`rwk.trackers.${name}.batch`) ?? 10),
    takenToday: candidates.filter((one) => one.tracker === name && one.taken).length,
  }));
}

/**
 * Takes one candidate of the layer's pass, and says it moved.
 *
 * @param candidate The candidate.
 */
function takeCandidate(candidate: Schemas["RwkCandidate"]): void {
  candidate.taken = true;
  candidate.notTaken = null;
  emit(RATIO_PASS_CHANGED, { run_uid: trackersState().ratioPass?.runUid });
}

/**
 * Runs one pass of the layer: the seeded candidates, taken when RWK is on.
 *
 * @returns The run that answers, or why none is asked.
 */
function runPass() {
  if (ratioMode() === "off") return refused(409, RATIO_OFF, "ratio.off");
  if (!ratioTrackerSettings().some((one) => one.enabled)) return refused(409, NO_RATIO_TRACKER, "ratio.no_tracker");
  const pass = trackersState().ratioPass;
  const runUid = `ratio-pass-${Date.now()}`;
  if (pass !== null) {
    const now = Math.floor(Date.now() / MILLISECONDS_PER_SECOND);
    Object.assign(pass, { runUid, mode: ratioMode(), byHand: true, startedAt: now, endedAt: now });
    pass.stoppedReason = ratioMode() === "trial" ? "trial" : null;
    if (ratioMode() === "on") pass.candidates.forEach(takeCandidate);
  }
  emit(RATIO_PASS_CHANGED, { run_uid: runUid });
  return { runUid };
}

/** Every route this subject answers. */
export function trackerRoutes(): MockRoute[] {
  return [
    route("readTrackers", GET, "/trackers", (): Schemas["Tracker"][] =>
      trackersState().trackers.map((tracker) => {
        const enabled = enabledOf(tracker.name);
        const disabled = disabledOf(tracker, enabled);
        return {
          ...tracker, alertThreshold: alertThresholdOf(tracker.name), enabled, disabled,
          ratioUnknownReason: ratioUnknownReasonOf(tracker, disabled),
          // THE CROSS-SEED'S COUNTS DERIVED FROM THE SAME PAIRS the downloads read answers, its torrents still in the client.
          crossSeed: trackerCrossSeed(tracker.name, trackersState().downloads),
        };
      }),
    ),
    route("readTrackerLedger", GET, "/trackers/{tracker}/ledger", (request) => {
      const tracker = trackersState().trackers.find((one) => one.name === request.parameters.tracker);
      if (tracker === undefined) return refused(404, NO_SUCH_TRACKER, "tracker.not_found");
      return ledgerOf(tracker, alertThresholdOf(tracker.name));
    }),
    route("markBrokenObligationSeen", POST, "/trackers/{tracker}/broken-obligations/{infoHash}/seen", (request) => {
      // SEEN IS NOT GONE: the row stays on its tracker, and leaves the alert's count.
      const tracker = trackersState().trackers.find((one) => one.name === request.parameters.tracker);
      const broken = tracker?.brokenObligations.find((row) => row.infoHash === request.parameters.infoHash);
      if (broken === undefined) return refused(404, NO_BROKEN_OBLIGATION, "tracker.broken_obligation_not_found");
      broken.seen = true;
      return broken;
    }),
    route("readRatioCosts", GET, "/trackers/ratio-costs", (): Schemas["RatioCosts"] => ratioCosts()),
    route("readTorrentYields", GET, "/trackers/yields", (): Schemas["TorrentYield"][] =>
      torrentYields(new Map(trackersState().downloads.map((entry) => [entry.infoHash, entry.sizeBytes])))),
    // THE ROOM OF THE RATIO TORRENTS, added up from the layer's own entries: no other environment shares this client.
    route("readRatioKeeper", GET, "/trackers/ratio-keeper", (): Schemas["RatioKeeper"] => ratioKeeper()),
    // RWK'S PASS: the layer answers the ask at once, with invented releases.
    route("readRatioPass", GET, "/trackers/ratio-keeper/pass", (): Schemas["RatioPassState"] =>
      ({ pendingRunUid: null, pendingCandidateId: null, last: trackersState().ratioPass })),
    route("runRatioPass", POST, "/trackers/ratio-keeper/pass", runPass),
    route("takeRatioCandidate", POST, "/trackers/ratio-keeper/candidates/{candidateId}/take", (request) => {
      if (ratioMode() === "off") return refused(409, RATIO_OFF, "ratio.off");
      const candidate = trackersState().ratioPass?.candidates.find((one) => one.id === request.parameters.candidateId);
      if (candidate === undefined) return refused(404, NO_SUCH_CANDIDATE, "ratio.candidate_not_found");
      takeCandidate(candidate);
      return { runUid: `ratio-take-${candidate.id}` };
    }),
    // THE RANKING EDITOR'S LIVE PREVIEW: read-only and pure, the fixed sample set
    // scored under the ranking the request carries.
    route("previewRanking", POST, "/acquisition/ranking/preview",
          (request) => previewOf(request.body as Schemas["RankingConfig"])),
    route("readDownloads", GET, "/acquisition/downloads", (): Schemas["Downloads"] => ({
      clientAvailable: trackersState().clientAvailable,
      clientOff: trackersState().clientOff,
      // THE MARK'S PAIRS FOLDED INTO THE SAME ANSWER (R-L17-k): no second read for them.
      // A CLIENT THAT DOES NOT ANSWER serves no entry, as the server does.
      downloads: trackersState().clientAvailable
        ? trackersState().downloads.map((entry) => ({
          ...entry, crossSeed: crossSeedOfEntry(entry), replacementWithheld: entry.replacementWithheld ?? null,
          ratioCost: entry.ratioCost === undefined ? ratioCostOfEntry(entry) : entry.ratioCost,
          // A CROSS-SEED OWES NOTHING, as the server judges it: no date.
          ...(isCrossSeedCopy(entry.infoHash) ? { deadline: null, deadlineState: "nothingOwed" as const, rulesTracker: null } : {}),
        }))
        : [],
      crossSeedQuota: crossSeedState().quota,
    })),
    route("readObligations", GET, "/acquisition/obligations", (): Schemas["Obligations"] => ({
      // AN OBLIGATION A CROSS-SEED CREATED says whose copy it is (§ 19 point 2).
      items: trackersState().obligations.map((obligation) => ({
        ...obligation, crossSeedOf: crossSeedOrigin(obligation, trackersState().downloads),
        // NOTHING OWED, whatever was stamped on it: no meeting, no breach, no ratio that frees.
        ...(isCrossSeedCopy(obligation.infoHash)
          ? { satisfiedAt: null, satisfiedBy: null, breachedAt: null, metEarlierAt: null, requiredRatio: null }
          : {}),
      })),
    })),
    route("removeDownload", DELETE, "/acquisition/downloads/{infoHash}", (request) => {
      // THE ENTRY LEAVES THE CLIENT, and a running obligation it owed is CLOSED
      // at that moment — released, never left reading in breach.
      const held = trackersState();
      const entryHash = request.parameters.infoHash;
      if (!held.downloads.some((entry) => entry.infoHash === entryHash)) {
        return refused(404, NO_SUCH_ENTRY, "download.not_found");
      }
      held.removals.push({ infoHash: entryHash, deleteFiles: field(request.body, "deleteFiles") === true });
      // EVERY ENTRY SHARING ITS FILES LEAVES WITH IT, in the same answer — a
      // cross-seed of the same content is the same files under another entry.
      const files = new Set(held.downloads.filter((entry) => entry.infoHash === entryHash).map((entry) => entry.name));
      const leaving = new Set(held.downloads.filter((entry) => files.has(entry.name)).map((entry) => entry.infoHash));
      const removed = [...leaving];
      held.downloads = held.downloads.filter((entry) => !leaving.has(entry.infoHash));
      const now = Math.floor(Date.now() / MILLISECONDS_PER_SECOND);
      const releasedOn = new Set<string>();
      for (const obligation of held.obligations) {
        // RELEASED HERE: the in-app message says the torrent left by this gesture.
        if (leaving.has(obligation.infoHash) && obligation.releasedAt === null) {
          Object.assign(obligation, { releasedAt: now, releasedBy: "removedHere" });
          // THE TRACKERS THAT HELD A RUNNING OBLIGATION the gesture closed, each once (K5-G2): one
          // already met or broken is released too, but was not running.
          if (obligation.satisfiedAt === null && obligation.breachedAt === null) releasedOn.add(obligation.sourceTracker);
        }
      }
      // THE LIBRARY GUARD (O-14), as the layer stands it in: an entry the dispatch already filed into the
      // library (its obligation names where) leaves with its files kept, whatever `deleteFiles` asked.
      const filed = new Set(held.obligations.filter((obligation) => obligation.dispatchedPath !== null)
        .map((obligation) => obligation.infoHash));
      const deleteFiles = field(request.body, "deleteFiles") === true;
      // THE FILES STAY FOR ALL OF THEM, as the server decides it once for the shared files.
      const filesKept = !deleteFiles ? [] : removed.filter((hash) => filed.has(hash));
      const filesKeptBecause = filesKept.length === 0 ? [] : ["library"];
      return { removed, releasedOn: [...releasedOn], filesKept, filesKeptBecause };
    }),
  ];
}
