// THE RIGHT EVERY OPERATION ASKS FOR — the refusal side of § 17, in one table.
//
// EVERY OPERATION THE LAYER ANSWERS IS NAMED HERE, a write AND a read (F28,
// F30): `operation-rights.test.ts` refuses a route this table does not name, so
// a new operation cannot arrive ungated by forgetting. `null` is a DECISION —
// the session's own acts, and the reads every account makes — never a default.
//
// A LIST IS « ANY OF »: Système's status is read by whoever may open Système or
// Maintenance, the settings catalogue by whoever opens the configuration or a
// page that shows a setting. A write names exactly one right, because the
// forbidden-writes list (ruling 23) subtracts rights and a write must be
// subtractable by name.
//
// THE CONTRACT CARRIES THIS TABLE as `x-rights` on every operation, the words
// a server refuses by: `npm run stamp-operation-rights` writes it there, the
// layer refuses by the contract's copy (`declared-rights.ts`), and
// `operation-rights.test.ts` refuses a contract that drifts from this table.
//
// THE ACQUISITION READS ARE NOT REFUSED: an account that may not see another's
// acquisitions reads its own subset on a 200 (`acquisition.see.others` is a
// filter, never a 403), and an account with no acquisition right reads an empty
// one.
import type { Right } from "../lib/rights";
import { mediumOfKey } from "./follow-key.ts";
import { closedAcquisition, keyOfJourney, keyTitle } from "./held-card.ts";

/** What one operation asks for: a right, any of several, or nothing. */
export type Asked = Right | readonly Right[] | null;

// The acquisition section's own door: requesting, or seeing everyone's.
const ACQUISITION: readonly Right[] = ["acquisition.request", "acquisition.see.others"];
// Piloting a tunnel: one's own, or any.
const PILOT: readonly Right[] = ["acquisition.pilot.own", "acquisition.pilot.any"];

/** Every operation, and what it asks for. */
export const OPERATION_RIGHTS: Readonly<Record<string, Asked>> = {
  // The session's own acts: every identity, under any ceiling (F28).
  readAccount: null,
  signIn: null,
  signOut: null,
  signInWithPlex: null,
  startPlexSignIn: null,
  // A local account's own password (the operator, 2026-10-03): a session act.
  // The owner's and a Plex-linked account's are refused by their kind, not a right.
  changeOwnPassword: null,
  // The account's own language, chosen in Profil (FG-1 B): a session act, no right.
  setOwnLanguage: null,
  // The account's own sessions, listed and ended in Profil (ruling Q4 A): a session act, no right.
  readOwnSessions: null,
  revokeOwnSession: null,
  readVersion: null,
  readHealth: null,
  // The account's own notification choices and its devices' tokens: each
  // account reads its own, and the read answers only the types its rights
  // receive (ruling Q1 A). WRITING THEM IS A SESSION ACT, NO RIGHT (the
  // operator, 2026-10-03: « tout le monde à le droit de changer les
  // notifications de son propre compte »): the read-only instance refuses
  // them by its server (`require_not_staging`), not by a right the ceiling
  // subtracts.
  readNotificationPreferences: null,
  updateNotificationPreference: null,
  registerPushDevice: null,
  // Forgetting a device and reading the public Web push configuration are the account's own acts too (K5-G5, K5-G8).
  unregisterPushDevice: null,
  readPushConfiguration: null,
  // The account's own in-app notices (a new sign-in): a session act, no right.
  readNotices: null,
  markNoticesRead: null,
  // The roster: « Comptes » manages it; the reassign chooser reads it narrowly (F46).
  readAccounts: ["accounts.manage", "acquisition.reassign"],
  createAccount: "accounts.manage",
  updateAccount: "accounts.manage",
  // A local account's provisional password, set again by an Admin (the
  // operator, 2026-10-03: « A »); the owner's and a Plex-linked account's are
  // refused by their kind.
  resetAccountPassword: "accounts.manage",
  // An account's access, cut or given back by an Admin (the operator,
  // 2026-10-04); the caller's role kind is the handler's check, as the reset's.
  setAccountAccess: "accounts.manage",
  // An account deleted by an Admin (§ 17); its role kind, the owner and the caller are the handler's checks.
  deleteAccount: "accounts.manage",
  createRole: "accounts.manage",
  updateRole: "accounts.manage",
  // A role nobody holds and nobody starts on (the operator, 2026-10-04; ruling A);
  // what it may not be is the handler's check, as the other role writes'.
  deleteRole: "accounts.manage",

  // An id several folders hold (§ 8): read and settled by who may delete one of them. Saying one is another medium
  // opens a decision: the right that settles decisions; the server asks the two others the act needs.
  readLibraryDuplicates: "library.delete",
  keepLibraryFolder: "library.delete",
  reidentifyLibraryFolder: "pipeline.control",
  readFolderIdentity: "pipeline.control",
  correctFolderIdentity: "pipeline.control",
  // The episodes the catalogue does not know: read and answered by who may rescrape.
  readOffCatalogue: "library.rescrape",
  acceptOffCatalogue: "library.rescrape",
  previewEpisodeCorrection: "library.rescrape",
  correctEpisode: "library.rescrape",
  undoEpisodeCorrection: "library.rescrape",
  dismissEpisodeCorrection: "library.rescrape",
  readLibraryItems: "library.read",
  readLibraryIndex: "library.read",
  readLibraryCategories: "library.read",
  readLibraryRecent: "library.read",
  readLibraryIncomplete: "library.read",
  readLibraryMembership: "library.read",
  // The exploration pages: a person's and a studio's titles. An account that may not ask for a title is served
  // what the library holds alone, by the handler.
  readPerson: "library.read",
  readPersonTitles: "library.read",
  readStudio: "library.read",
  readStudioTitles: "library.read",
  readMediaSheet: "library.read",
  readMediaSeasons: "library.read",
  readMediaFiles: "library.read",
  readMediaPoster: "library.read",
  deleteLibraryItems: "library.delete",
  previewLibraryDeletion: "library.delete",
  rescrapeMedia: "library.rescrape",
  // THE ACTS THAT WAIT THEIR TURN: every account reads and takes back its own; the handler scopes them.
  readQueuedActs: null,
  cancelQueuedAct: null,

  readFollows: null,
  readFollowCompleteness: null,
  readAcquisitionQueue: null,
  readAcquisitionStatus: null,
  readJourney: null,
  readDecisions: ACQUISITION,
  readStaging: ACQUISITION,
  readStagedMediaCopies: ACQUISITION,
  readStagingDestinations: ACQUISITION,
  // SEARCHING SERVES ONLY ADDING, so it asks the right to request: an instance
  // that cannot add (staging) keeps its « ＋ » closed, search included.
  readSuggestions: "acquisition.request",
  readRecommendationSources: ["acquisition.request", "system.view", "configuration.view"],
  rejectSuggestion: "acquisition.request",
  undoSuggestionRejection: "acquisition.request",
  // THE FOLLOW RULES ARE THEIR ACCOUNT'S OWN: stating one is following ahead of time, asking for a proposal is « Suivre ».
  readFollowRules: "acquisition.request",
  readFollowRuleMatches: "acquisition.request",
  searchRuleSubjects: "acquisition.request",
  previewFollowRule: "acquisition.request",
  createFollowRule: "acquisition.follow",
  updateFollowRule: "acquisition.follow",
  deleteFollowRule: "acquisition.follow",
  requestRuleMatches: "acquisition.request",
  refuseRuleMatch: "acquisition.request",
  undoRuleMatchRefusal: "acquisition.request",
  searchProviders: "acquisition.request",
  searchProviderById: "acquisition.request",
  readReleases: PILOT,
  createFollow: "acquisition.request",
  estimateFollows: "acquisition.request",
  // ANY COPY OF ONE'S CHOICE replaces what the library holds; a strictly better one is choosing one's own quality.
  askReplacement: ["library.delete", "acquisition.quality.own"],
  updateFollow: "acquisition.follow",
  deleteFollow: "acquisition.follow",
  restoreFollow: "acquisition.follow",
  searchForFollow: PILOT,
  grabForFollow: PILOT,
  grabSeasonForFollow: PILOT,
  takeSeasonEpisodes: PILOT,
  setEpisodeAside: PILOT,
  resumeSeason: PILOT,
  requeueJourney: PILOT,
  setJourneyYear: PILOT,
  answerJourneyAudio: PILOT,
  // NO RIGHT OPENS IT: the handler refuses whoever neither asked for the medium nor pilots every acquisition, as
  // the server does — the mark settles it for everybody.
  dismissClosure: null,
  rescrapeJourney: PILOT,
  readJoinedProfile: "acquisition.request",
  setAcquisitionProfile: "acquisition.quality.own",
  setAcquisitionPause: "acquisition.pause.own",
  reassignRequester: "acquisition.reassign",

  runDetection: "pipeline.control",
  deleteStagedMedia: "pipeline.control",
  deleteQuarantined: "pipeline.control",
  returnQuarantined: "pipeline.control",
  continueStagedMedia: "pipeline.control",
  discardStagedMedia: "pipeline.control",
  reclassifyStagedMedia: "pipeline.control",
  restoreReclassifiedMedia: "pipeline.control",
  resolvePlexMatch: "pipeline.control",
  // ABANDONING A FILED MEDIUM'S JOURNEY is the pipeline's decision, as its staged folder's is: the
  // server's own `TunnelService.abandon` asks `discardStagedMedia`'s right.
  abandonJourney: "pipeline.control",
  resolveDecision: "pipeline.control",
  reopenDecision: "pipeline.control",
  unresolveDecision: "pipeline.control",
  enqueueForResolution: "pipeline.control",
  dismissDecision: "pipeline.control",
  searchForDecision: "pipeline.control",
  runPipeline: "pipeline.control",
  pausePipeline: "pipeline.control",
  resumePipeline: "pipeline.control",
  killPipeline: "pipeline.control",
  setWatcher: "pipeline.control",
  runMaintenanceAction: "pipeline.control",

  readPipeline: "system.view",
  readPipelineHistory: "system.view",
  readRun: "system.view",
  readServices: "system.view",
  readDependencies: "system.view",
  readErrors: "system.view",
  readSchedulers: "system.view",
  readDisks: "system.view",
  readIndexHealth: "system.view",
  readMaintenanceActions: "system.view",
  readQuarantine: "system.view",
  readOwedMedia: "system.view",
  readDeletionJournal: "system.view",
  readLocks: "system.view",

  readTrackers: "trackers.view",
  readTrackerLedger: "trackers.view",
  readRatioCosts: "trackers.view",
  readTorrentYields: "trackers.view",
  readRatioKeeper: "trackers.view",
  readRatioPass: "trackers.view",
  runRatioPass: "trackers.control",
  takeRatioCandidate: "trackers.control",
  readDownloads: "trackers.view",
  readObligations: "trackers.view",
  // THE MEDIA SHEET'S BLOCK summarises the Trackers page: the same right (L18 § 1.2).
  readMediaCrossSeed: "trackers.view",
  removeDownload: "trackers.control",
  markBrokenObligationSeen: "trackers.control",
  cutCrossSeed: "trackers.control",
  searchCrossSeed: "trackers.control",
  // PUBLISHING AT A THIRD PARTY is its own right, never implied by `trackers.control` (L23 DESIGN § 0.2).
  readCrossSeedUpload: "trackers.upload",
  uploadCrossSeed: "trackers.upload",
  settleCrossSeedUpload: "trackers.upload",
  discardCrossSeedDraft: "trackers.upload",
  writeCrossSeedExclusion: "trackers.control",
  undoCrossSeedExclusion: "trackers.control",

  readSettings: ["configuration.view", "trackers.view", "system.view"],
  readConfigurationStatus: ["configuration.view", "system.view"],
  readSecrets: "configuration.view",
  readConfigurationFiles: "configuration.view",
  readConfigurationFile: "configuration.view",
  updateSecrets: "configuration.write",
  updateConfigurationFile: "configuration.write",
  restartWeb: "configuration.write",
  readRestartEffects: "configuration.write",
  previewRanking: "configuration.write",

  // PlexRemote's reads: one right opens the module; what each reader sees of
  // others is cut by the server (`playback.see.home`, `playback.see.all`).
  readPlaybacks: "playback.view",
  readViewings: "playback.view",
  readViewingChoices: "playback.view",
  readViewingPoster: "playback.view",
  readMediumViewings: "playback.view",
  // The remote, « Lire sur » and the queue; ending anybody's playback is its own right.
  readRemoteDevices: "playback.command",
  readRemote: "playback.command",
  readRemoteResume: "playback.command",
  // An episode's picture: drawn by the history and by the remote alike.
  readEpisodeStill: ["playback.view", "playback.command"],
  commandRemote: "playback.command",
  playOnDevice: "playback.command",
  changeRemoteQueue: "playback.command",
  stopPlayback: "playback.stop",
};

/**
 * Whether the signed-in account may call one operation.
 *
 * @param asked What the operation asks for.
 * @param holdsAny The account's own test, from the model.
 * @returns True when nothing is asked or one asked right is held.
 */
export function allowed(asked: Asked, holdsAny: (rights: readonly Right[]) => boolean): boolean {
  if (asked === null) return true;
  return holdsAny(typeof asked === "string" ? [asked] : asked);
}

/**
 * The operations that act on ONE acquisition and ask it to be the caller's own
 * (§ 17's own tunnel, F27): `acquisition.pilot.own` opens them on an
 * acquisition the caller is among the requesters of, `acquisition.pilot.any` on
 * every one.
 */
export const OWN_SCOPED: ReadonlySet<string> = new Set([
  "searchForFollow",
  "grabForFollow",
  "grabSeasonForFollow", "takeSeasonEpisodes",
  "setEpisodeAside",
  "resumeSeason",
  "requeueJourney",
  "setJourneyYear",
  "answerJourneyAudio",
  "rescrapeJourney",
  "updateFollow",
  "deleteFollow",
]);

/**
 * The acquisition one call acts on, by its title.
 *
 * @param parameters What the path template captured.
 * @param query The request's query.
 * @returns The title — a follow's key is read to its medium's title, and a journey's key to its acquisition's.
 */
export function subjectOf(parameters: Record<string, string>, query: URLSearchParams): string {
  // A follow's address is its medium's key: the requesters are held by title.
  const keyed = parameters.followedId === undefined ? undefined : mediumOfKey(parameters.followedId)?.title;
  return keyed ?? parameters.followedId ?? journeyTitle(parameters.journeyId) ?? parameters.infoHash
    ?? query.get("title") ?? "";
}

/**
 * The title a journey's key names (K4b-G1), a closed tunnel's as its acquisition's.
 *
 * @param journeyId The key the path captured, if it captured one.
 * @returns The title, or undefined when there is no key or the layer never issued it.
 */
function journeyTitle(journeyId: string | undefined): string | undefined {
  const key = journeyId === undefined ? null : keyOfJourney(journeyId);
  if (key === null) return undefined;
  return keyTitle(closedAcquisition(key) ?? key);
}
